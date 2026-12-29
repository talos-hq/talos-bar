//! Schema-mismatch warning detection and settings-preserving binary self-update helpers (#79).

#![allow(dead_code)]

use std::fs;
use std::path::{Path, PathBuf};

const ALLOWLISTED_HOSTS: [&str; 3] = [
    "github.com",
    "objects.githubusercontent.com",
    "releases.githubusercontent.com",
];

/// Pure FIPS-180-4 SHA-256 hex digest with zero external crate dependencies.
pub fn sha256_hex(data: &[u8]) -> String {
    const K: [u32; 64] = [
        0x428a_2f98,
        0x7137_4491,
        0xb5c0_fbcf,
        0xe9b5_dba5,
        0x3956_c25b,
        0x59f1_11f1,
        0x923f_82a4,
        0xab1c_5ed5,
        0xd807_aa98,
        0x1283_5b01,
        0x2431_85be,
        0x550c_7dc3,
        0x72be_5d74,
        0x80de_b1fe,
        0x9bdc_06a7,
        0xc19b_f174,
        0xe49b_69c1,
        0xefbe_4786,
        0x0fc1_9dc6,
        0x240c_a1cc,
        0x2de9_2c6f,
        0x4a74_84aa,
        0x5cb0_a9dc,
        0x76f9_88da,
        0x983e_5152,
        0xa831_c66d,
        0xb003_27c8,
        0xbf59_7fc7,
        0xc6e0_0bf3,
        0xd5a7_9147,
        0x06ca_6351,
        0x1429_2967,
        0x27b7_0a85,
        0x2e1b_2138,
        0x4d2c_6dfc,
        0x5338_0d13,
        0x650a_7354,
        0x766a_0abb,
        0x81c2_c92e,
        0x9272_2c85,
        0xa2bf_e8a1,
        0xa81a_664b,
        0xc24b_8b70,
        0xc76c_51a3,
        0xd192_e819,
        0xd699_0624,
        0xf40e_3585,
        0x106a_a070,
        0x19a4_c116,
        0x1e37_6c08,
        0x2748_774c,
        0x34b0_bcb5,
        0x391c_0cb3,
        0x4ed8_aa4a,
        0x5b9c_ca4f,
        0x682e_6ff3,
        0x748f_82ee,
        0x78a5_636f,
        0x84c8_7814,
        0x8cc7_0208,
        0x90be_fffa,
        0xa450_6ceb,
        0xbef9_a3f7,
        0xc671_78f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09_e667,
        0xbb67_ae85,
        0x3c6e_f372,
        0xa54f_f53a,
        0x510e_527f,
        0x9b05_688c,
        0x1f83_d9ab,
        0x5be0_cd19,
    ];
    let bit_len = (data.len() as u64).wrapping_mul(8);
    let mut buf = data.to_vec();
    buf.push(0x80);
    while (buf.len() % 64) != 56 {
        buf.push(0);
    }
    buf.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in buf.chunks_exact(64) {
        let mut w = [0u32; 64];
        for (i, word) in chunk.chunks_exact(4).enumerate() {
            w[i] = u32::from_be_bytes([word[0], word[1], word[2], word[3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (slot, delta) in h.iter_mut().zip([a, b, c, d, e, f, g, hh]) {
            *slot = slot.wrapping_add(delta);
        }
    }
    let mut out = String::with_capacity(64);
    for word in h {
        use std::fmt::Write;
        let _ = write!(&mut out, "{word:08x}");
    }
    out
}

pub fn is_allowlisted_release_url(url: &str) -> bool {
    let Some(rest) = url.trim().strip_prefix("https://") else {
        return false;
    };
    let (authority, path) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, ""),
    };
    let host = authority
        .split(':')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    if !ALLOWLISTED_HOSTS.contains(&host.as_str()) {
        return false;
    }
    if host == "github.com" {
        return path.starts_with("/talos-hq/talos-bar/releases/");
    }
    true
}

pub fn is_externally_managed(binary: &Path) -> bool {
    binary.to_string_lossy().starts_with("/nix/store/")
}

/// Verify SHA-256 of `new_bytes` and atomically swap `target` while keeping `.prev` backup.
/// Never touches `~/.config/talos-bar/*` settings or keys.
pub fn verified_atomic_swap(
    target: &Path,
    new_bytes: &[u8],
    expected_sha256: &str,
) -> Result<PathBuf, String> {
    if is_externally_managed(target) {
        return Err("Binary is Nix-managed; upgrade via package manager".to_owned());
    }
    let actual = sha256_hex(new_bytes);
    if actual != expected_sha256.trim().to_ascii_lowercase() {
        return Err("SHA-256 verification failed".to_owned());
    }
    let tmp = target.with_extension("new.tmp");
    let backup = PathBuf::from(format!("{}.prev", target.display()));
    fs::write(&tmp, new_bytes).map_err(|e| format!("write tmp: {e}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&tmp, fs::Permissions::from_mode(0o755))
            .map_err(|e| format!("chmod tmp: {e}"))?;
    }
    if target.exists() {
        fs::copy(target, &backup).map_err(|e| format!("backup: {e}"))?;
    }
    fs::rename(&tmp, target).map_err(|e| format!("atomic swap: {e}"))?;
    Ok(backup)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_matches_nist_vectors() {
        assert_eq!(
            sha256_hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn allowlist_and_atomic_swap_preserve_settings() {
        assert!(is_allowlisted_release_url(
            "https://github.com/talos-hq/talos-bar/releases/download/v0.5.2/bin"
        ));
        assert!(!is_allowlisted_release_url(
            "http://github.com/talos-hq/talos-bar/releases/download/v0.5.2/bin"
        ));
        assert!(!is_allowlisted_release_url("https://evil.example.com/bin"));
        assert!(is_externally_managed(Path::new(
            "/nix/store/abc-talos-bar/bin/talos-bar"
        )));

        let root = std::env::temp_dir().join(format!("talos-bar-upd-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).expect("mkdir");
        let cfg = root.join("config.toml");
        fs::write(
            &cfg,
            "[remote]\nurl = \"https://www.zachvorhies.com/api/bar/v1\"\n",
        )
        .expect("cfg");
        let bin = root.join("talos-bar");
        fs::write(&bin, b"old-binary").expect("old");

        assert!(verified_atomic_swap(&bin, b"new-binary", &"0".repeat(64)).is_err());
        assert_eq!(fs::read(&bin).expect("still old"), b"old-binary");

        let digest = sha256_hex(b"new-binary");
        let backup = verified_atomic_swap(&bin, b"new-binary", &digest).expect("swap");
        assert_eq!(fs::read(&bin).expect("swapped"), b"new-binary");
        assert_eq!(fs::read(&backup).expect("backup"), b"old-binary");
        assert!(
            fs::read_to_string(&cfg)
                .expect("cfg intact")
                .contains("zachvorhies.com")
        );
        let _ = fs::remove_dir_all(&root);
    }
}
