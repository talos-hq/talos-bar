//! Unified `#`-fragment remote connection URL, mode-600 key storage, and Export/Import (#78).

#![allow(dead_code)]

use std::fs;
use std::path::{Path, PathBuf};

const MIN_KEY_LEN: usize = 16;
const TRAILING_ENDPOINTS: [&str; 3] = ["/state", "/stream", "/schema"];
const FORBIDDEN_QUERY_KEYS: [&str; 6] = ["key", "api_key", "apikey", "token", "bearer", "secret"];

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ParsedConnection {
    pub base_url: String,
    pub api_key: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RemoteStatus {
    pub url: String,
    pub api_key: String,
    pub key_source: String,
    pub error: String,
}

impl RemoteStatus {
    pub fn configured(&self) -> bool {
        !self.url.is_empty() && !self.api_key.is_empty() && self.error.is_empty()
    }
}

fn is_localhost(host: &str) -> bool {
    matches!(host, "127.0.0.1" | "localhost" | "[::1]" | "::1")
}

fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%'
            && i + 2 < bytes.len()
            && let (Some(hi), Some(lo)) = (hex_val(bytes[i + 1]), hex_val(bytes[i + 2]))
        {
            out.push((hi << 4) | lo);
            i += 3;
            continue;
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn hex_val(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn query_has_forbidden_key(query: &str) -> bool {
    for pair in query.split('&') {
        let k = pair
            .split('=')
            .next()
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
        if FORBIDDEN_QUERY_KEYS.contains(&k.as_str()) {
            return true;
        }
    }
    false
}

fn normalize_base_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    let (scheme, rest) = trimmed
        .split_once("://")
        .ok_or_else(|| "Remote URL must include https:// scheme".to_owned())?;
    let scheme_low = scheme.to_ascii_lowercase();
    let (authority, path_and_q) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, ""),
    };
    if authority.contains('@') {
        return Err("Remote URL must not embed userinfo credentials".to_owned());
    }
    let host = if authority.starts_with('[') {
        authority
            .split(']')
            .next()
            .unwrap_or("")
            .trim_start_matches('[')
    } else {
        authority.split(':').next().unwrap_or("")
    }
    .to_ascii_lowercase();
    if host.is_empty() {
        return Err("Remote URL must include a hostname".to_owned());
    }
    if scheme_low != "https" && !(scheme_low == "http" && is_localhost(&host)) {
        return Err(
            "Remote URL must use https:// (http:// is allowed only for localhost)".to_owned(),
        );
    }
    let (raw_path, query) = match path_and_q.split_once('?') {
        Some((p, q)) => (p, Some(q)),
        None => (path_and_q, None),
    };
    if let Some(q) = query {
        if query_has_forbidden_key(q) {
            return Err(
                "API key must be in the # fragment, never in URL query parameters".to_owned(),
            );
        }
        return Err("Remote base URL must not contain query parameters".to_owned());
    }
    let mut path = raw_path.trim_end_matches('/').to_owned();
    for suffix in TRAILING_ENDPOINTS {
        if let Some(stripped) = path.strip_suffix(suffix) {
            path = stripped.trim_end_matches('/').to_owned();
            break;
        }
    }
    if path.is_empty() {
        path = "/api/bar/v1".to_owned();
    }
    Ok(format!("{scheme_low}://{authority}{path}"))
}

fn extract_fragment_key(fragment: &str) -> Result<String, String> {
    let frag = fragment.trim();
    if frag.is_empty() {
        return Err("Connection URL must include #<API_KEY> fragment".to_owned());
    }
    let key = if frag.contains('=') {
        frag.split('&')
            .find_map(|pair| {
                let (k, v) = pair.split_once('=')?;
                matches!(k.trim(), "key" | "api_key").then(|| percent_decode(v.trim()))
            })
            .unwrap_or_default()
    } else {
        percent_decode(frag)
    };
    let key = key.trim().to_owned();
    if key.len() < MIN_KEY_LEN || key.chars().any(char::is_whitespace) {
        return Err(
            "API key in # fragment is missing, too short, or contains whitespace".to_owned(),
        );
    }
    Ok(key)
}

/// Parse a `#`-fragment connection URL (`https://...#<API_KEY>` or `talosbar://connect?url=...#key=...`).
pub fn parse_connection_url(raw: &str) -> Result<ParsedConnection, String> {
    let cleaned = raw.trim();
    if cleaned.is_empty() {
        return Err("Connection URL is empty".to_owned());
    }
    let (before_frag, frag) = match cleaned.split_once('#') {
        Some((b, f)) => (b, f),
        None => (cleaned, ""),
    };
    if let Some(rest) = before_frag.strip_prefix("talosbar://") {
        let (host, query) = rest.split_once('?').unwrap_or((rest, ""));
        if !host.eq_ignore_ascii_case("connect") {
            return Err("Unsupported talosbar:// URI (expected talosbar://connect)".to_owned());
        }
        if query_has_forbidden_key(query) {
            return Err(
                "API key must be in the # fragment, never in URL query parameters".to_owned(),
            );
        }
        let target = query
            .split('&')
            .find_map(|pair| {
                let (k, v) = pair.split_once('=')?;
                (k.trim() == "url").then(|| percent_decode(v.trim()))
            })
            .ok_or_else(|| "talosbar://connect URI must specify url=...".to_owned())?;
        return Ok(ParsedConnection {
            base_url: normalize_base_url(&target)?,
            api_key: extract_fragment_key(frag)?,
        });
    }
    if let Some((_, q)) = before_frag.split_once('?')
        && query_has_forbidden_key(q)
    {
        return Err("API key must be in the # fragment, never in URL query parameters".to_owned());
    }
    Ok(ParsedConnection {
        base_url: normalize_base_url(before_frag)?,
        api_key: extract_fragment_key(frag)?,
    })
}

pub fn build_connection_url(base_url: &str, api_key: &str) -> Result<String, String> {
    let norm = normalize_base_url(base_url)?;
    let key = api_key.trim();
    if key.len() < MIN_KEY_LEN {
        return Err("API key is missing or too short".to_owned());
    }
    Ok(format!("{norm}#{key}"))
}

pub fn mask_connection_url(base_url: &str, api_key: &str) -> String {
    let clean = base_url.trim().trim_end_matches('/');
    let key = api_key.trim();
    let tail = if key.len() >= 4 {
        &key[key.len() - 4..]
    } else {
        "****"
    };
    format!("{clean}#••••••••{tail}")
}

pub fn default_config_dir() -> Option<PathBuf> {
    std::env::var_os("XDG_CONFIG_HOME")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))
        .map(|base| base.join("talos-bar"))
}

pub fn read_private_key(path: &Path) -> Result<Option<String>, String> {
    if !path.exists() {
        return Ok(None);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = fs::metadata(path)
            .map_err(|e| format!("cannot stat {}: {e}", path.display()))?
            .permissions()
            .mode()
            & 0o777;
        if mode & 0o077 != 0 {
            return Err(format!(
                "{} permissions too open ({mode:#o}); run: chmod 600 {}",
                path.display(),
                path.display()
            ));
        }
    }
    let text =
        fs::read_to_string(path).map_err(|e| format!("cannot read {}: {e}", path.display()))?;
    let trimmed = text.trim().to_owned();
    Ok((!trimmed.is_empty()).then_some(trimmed))
}

pub fn write_private_key(path: &Path, key: &str) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("mkdir {}: {e}", parent.display()))?;
    }
    let tmp = path.with_extension("tmp");
    fs::write(&tmp, format!("{}\n", key.trim()))
        .map_err(|e| format!("write {}: {e}", tmp.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600))
            .map_err(|e| format!("chmod 600 {}: {e}", tmp.display()))?;
    }
    fs::rename(&tmp, path).map_err(|e| format!("rename {}: {e}", path.display()))?;
    Ok(())
}

pub fn upsert_remote_url_in_toml(config_path: &Path, url: &str) -> Result<(), String> {
    let existing = match fs::read_to_string(config_path) {
        Ok(text) => text,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => String::new(),
        Err(err) => return Err(format!("read {}: {err}", config_path.display())),
    };
    let escaped = url.replace('\\', "\\\\").replace('"', "\\\"");
    let url_line = format!("url = \"{escaped}\"");
    let mut out = Vec::new();
    let mut in_remote = false;
    let mut saw_remote = false;
    let mut replaced = false;
    for line in existing.lines() {
        let trimmed = line.trim();
        if trimmed.starts_with('[') {
            if in_remote && !replaced {
                out.push(url_line.clone());
                replaced = true;
            }
            in_remote = trimmed == "[remote]";
            if in_remote {
                saw_remote = true;
            }
            out.push(line.to_owned());
            continue;
        }
        if in_remote && trimmed.starts_with("url") && trimmed[3..].trim_start().starts_with('=') {
            out.push(url_line.clone());
            replaced = true;
            continue;
        }
        out.push(line.to_owned());
    }
    if in_remote && !replaced {
        out.push(url_line);
    } else if !saw_remote {
        if out.last().is_some_and(|l| !l.trim().is_empty()) {
            out.push(String::new());
        }
        out.push("[remote]".to_owned());
        out.push(url_line);
    }
    if let Some(parent) = config_path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("mkdir {}: {e}", parent.display()))?;
    }
    let body = format!("{}\n", out.join("\n").trim_end_matches('\n'));
    fs::write(config_path, body).map_err(|e| format!("write {}: {e}", config_path.display()))
}

pub fn save_connection_url(dir: &Path, raw_url: &str) -> Result<ParsedConnection, String> {
    let parsed = parse_connection_url(raw_url)?;
    write_private_key(&dir.join("remote_key"), &parsed.api_key)?;
    upsert_remote_url_in_toml(&dir.join("config.toml"), &parsed.base_url)?;
    Ok(parsed)
}

#[cfg(test)]
mod tests {
    use super::*;

    const KEY: &str = "aaron_scoped_secret_key_0123456789abcdef012345";

    #[test]
    fn parses_fragment_urls_and_rejects_query_keys() {
        let p = parse_connection_url(&format!("https://www.zachvorhies.com/api/bar/v1#{KEY}"))
            .expect("ok");
        assert_eq!(p.base_url, "https://www.zachvorhies.com/api/bar/v1");
        assert_eq!(p.api_key, KEY);

        let p2 = parse_connection_url(&format!(
            "talosbar://connect?url=https%3A%2F%2Fwww.zachvorhies.com%2Fapi%2Fbar%2Fv1#key={KEY}"
        ))
        .expect("ok");
        assert_eq!(p2.base_url, "https://www.zachvorhies.com/api/bar/v1");
        assert_eq!(p2.api_key, KEY);

        assert!(
            parse_connection_url(&format!("https://www.zachvorhies.com/api/bar/v1?key={KEY}"))
                .is_err()
        );
        assert!(
            parse_connection_url(&format!("http://www.zachvorhies.com/api/bar/v1#{KEY}")).is_err()
        );
        assert!(parse_connection_url(&format!("http://127.0.0.1:8080/api/bar/v1#{KEY}")).is_ok());
    }

    #[test]
    fn saves_mode_600_key_and_preserves_toml_without_key() {
        let dir =
            std::env::temp_dir().join(format!("talos-bar-remote-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("mkdir");
        fs::write(dir.join("config.toml"), "[clock]\nseconds = true\n").expect("write");

        let parsed = save_connection_url(
            &dir,
            &format!("https://www.zachvorhies.com/api/bar/v1#{KEY}"),
        )
        .expect("save");
        assert_eq!(parsed.base_url, "https://www.zachvorhies.com/api/bar/v1");

        let toml = fs::read_to_string(dir.join("config.toml")).expect("read toml");
        assert!(toml.contains("seconds = true"));
        assert!(toml.contains("url = \"https://www.zachvorhies.com/api/bar/v1\""));
        assert!(!toml.contains(KEY));

        let read_back = read_private_key(&dir.join("remote_key")).expect("read key");
        assert_eq!(read_back.as_deref(), Some(KEY));
        let exported = build_connection_url(&parsed.base_url, KEY).expect("export");
        assert_eq!(
            exported,
            format!("https://www.zachvorhies.com/api/bar/v1#{KEY}")
        );
        let _ = fs::remove_dir_all(&dir);
    }
}
