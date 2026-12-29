//! talos-searchd: the search daemon behind talos-bar's Super+Space popup.
//!
//! Every OS touchpoint goes through kernal-api: the global hotkey, the app catalog, launching,
//! and the IPC endpoint the Qt popup connects to. The wire protocol is one JSON object per line:
//!
//! - `{"op":"query","q":"fire"}` → `{"hits":[...]}`; a hit may carry `"complete":"go/mail"`, the
//!   text a client's Tab puts in the query box (go/ link completions, see `golinks.rs`)
//! - `{"op":"activate","id":"app:firefox.desktop"}` → `{"ok":true}`
//! - `{"op":"subscribe"}` → `{"ok":true}`, then `{"event":"show"}` per hotkey press
//! - `{"op":"ping"}` → `{"ok":true}`
//! - `{"op":"show"}` → `{"ok":true,"subscribers":N}`; subscribers get `{"event":"show"}`, exactly
//!   as for a hotkey press (the Rust bar's search button)
//! - `{"op":"status"}` → `{"ok":true,"subscribers":N}`: how many `subscribe` streams are open
//! - `{"op":"dictate","action":"start"}` → `{"ok":true}`; talos-vox starts recording
//! - `{"op":"dictate","action":"stop"}` → `{"ok":true}`, then subscribers get
//!   `{"event":"dictation","text":"..."}` once talos-vox has transcribed it

mod env_keys;
mod golinks;
mod search;

use env_keys::EnvKey;
use kernal_api::app_catalog::{self, AppEntry};
use kernal_api::global_hotkey::{Chord, HotkeyEvent, HotkeyHandle, HotkeyOptions};
use kernal_api::{IpcAsyncListener, IpcEndpoint};
use serde::{Deserialize, Serialize};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::{AsyncBufReadExt as _, AsyncReadExt as _, AsyncWriteExt as _, BufReader};
use tokio::sync::{Mutex, broadcast};

const CATALOG_TTL: Duration = Duration::from_secs(30);
const MAX_LINE: usize = 4096;

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase")]
enum Request {
    Query { q: String },
    Activate { id: String },
    Subscribe,
    Ping,
    Show,
    Status,
    Dictate { action: DictateAction },
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum DictateAction {
    Start,
    Stop,
}

#[derive(Serialize)]
#[serde(untagged)]
enum Response {
    Hits { hits: Vec<search::Hit> },
    Ok { ok: bool },
    Status { ok: bool, subscribers: usize },
    Error { error: String },
}

#[derive(Clone, Serialize)]
#[serde(tag = "event", rename_all = "lowercase")]
enum DaemonEvent {
    Show,
    Dictation { text: String },
}

#[derive(Deserialize)]
struct VoxOutcome {
    text: Option<String>,
}

/// Dictation is talos-vox's daemon driven through its CLI: it owns the mic (through kernal-api's
/// audio capture) and the model, and writes each transcript to a file we name.
struct Vox {
    bin: String,
    transcript: std::path::PathBuf,
}

impl Vox {
    async fn run(&self, args: &[&str], timeout: Duration) -> Option<Vec<u8>> {
        let spec = kernal_api::SpawnSpec::new(&self.bin).args(args);
        match kernal_api::run_bounded_command_async(spec, timeout, 1 << 16).await {
            Ok(out) if out.exit.raw_code() == 0 => Some(out.stdout),
            Ok(out) => {
                let stderr = String::from_utf8_lossy(&out.stderr);
                eprintln!(
                    "talos-searchd: {} {args:?} exited {}: {}",
                    self.bin,
                    out.exit.raw_code(),
                    stderr.trim()
                );
                None
            }
            Err(err) => {
                eprintln!("talos-searchd: {} {args:?}: {err}", self.bin);
                None
            }
        }
    }

    async fn start(&self) -> bool {
        let file = format!("--file={}", self.transcript.display());
        self.run(
            &["record", "start", &file, "--no-osd"],
            Duration::from_secs(5),
        )
        .await
        .is_some()
    }

    /// Stops recording and waits for the transcript; None when there was nothing to transcribe.
    async fn stop(&self) -> Option<String> {
        let out = self
            .run(
                &["record", "stop", "--wait", "--json", "--timeout", "60"],
                Duration::from_secs(70),
            )
            .await?;
        let outcome: VoxOutcome = serde_json::from_slice(&out).ok()?;
        let text = outcome.text?.trim().to_owned();
        (!text.is_empty()).then_some(text)
    }
}

struct State {
    apps: Mutex<(Instant, Vec<AppEntry>)>,
    events: broadcast::Sender<DaemonEvent>,
    /// App-catalog id that opens `url:` hits, e.g. `brave-browser.desktop`.
    browser: Option<String>,
    /// Known go/ links (links file + history), for completion.
    go: Mutex<golinks::GoLinks>,
    vox: Vox,
}

impl State {
    async fn apps(&self) -> Vec<AppEntry> {
        let mut cached = self.apps.lock().await;
        if cached.1.is_empty() || cached.0.elapsed() > CATALOG_TTL {
            *cached = (Instant::now(), app_catalog::list_apps().await);
        }
        cached.1.clone()
    }

    async fn query(&self, q: &str) -> Vec<search::Hit> {
        let apps = self.apps().await;
        let links = self.go.lock().await.all();
        search::rank(q, &apps, &links, 12)
    }

    async fn activate(&self, id: &str) -> bool {
        if let Some(uri) = id.strip_prefix("url:") {
            let opened = self.open_url(uri).await;
            if opened && let Some(name) = golinks::name_of_url(uri) {
                self.go.lock().await.record(name);
            }
            return opened;
        }
        let Some(app_id) = id.strip_prefix("app:") else {
            return false;
        };
        let apps = self.apps().await;
        match apps.iter().find(|a| a.id == app_id) {
            Some(app) => app_catalog::launch(app).await.is_ok(),
            None => false,
        }
    }

    /// Links open in a new window of `--browser` when it is installed, else the default handler.
    async fn open_url(&self, uri: &str) -> bool {
        if let Some(browser) = &self.browser {
            let apps = self.apps().await;
            if let Some(app) = apps.iter().find(|a| &a.id == browser) {
                let options = app_catalog::OpenOptions { new_window: true };
                return app_catalog::open_uri_with(app, uri, options).await.is_ok();
            }
            eprintln!("talos-searchd: browser {browser} is not installed; using the default");
        }
        app_catalog::open_uri(uri).await.is_ok()
    }
}

async fn serve<S>(stream: S, state: Arc<State>)
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin,
{
    let (read, mut write) = tokio::io::split(stream);
    let mut lines = BufReader::new(read).take(1 << 20).lines();
    while let Ok(Some(line)) = lines.next_line().await {
        if line.len() > MAX_LINE {
            break;
        }
        let reply = match serde_json::from_str::<Request>(&line) {
            Ok(Request::Query { q }) => Response::Hits {
                hits: state.query(&q).await,
            },
            Ok(Request::Activate { id }) => Response::Ok {
                ok: state.activate(&id).await,
            },
            Ok(Request::Ping) => Response::Ok { ok: true },
            Ok(Request::Show) => {
                let _ = state.events.send(DaemonEvent::Show);
                Response::Status {
                    ok: true,
                    subscribers: state.events.receiver_count(),
                }
            }
            Ok(Request::Status) => Response::Status {
                ok: true,
                subscribers: state.events.receiver_count(),
            },
            Ok(Request::Dictate {
                action: DictateAction::Start,
            }) => Response::Ok {
                ok: state.vox.start().await,
            },
            Ok(Request::Dictate {
                action: DictateAction::Stop,
            }) => {
                let state = Arc::clone(&state);
                tokio::spawn(async move {
                    if let Some(text) = state.vox.stop().await {
                        let _ = state.events.send(DaemonEvent::Dictation { text });
                    }
                });
                Response::Ok { ok: true }
            }
            Ok(Request::Subscribe) => {
                if write.write_all(b"{\"ok\":true}\n").await.is_err() {
                    return;
                }
                let mut events = state.events.subscribe();
                while let Ok(event) = events.recv().await {
                    let mut out = serde_json::to_vec(&event).unwrap_or_default();
                    out.push(b'\n');
                    if write.write_all(&out).await.is_err() {
                        return;
                    }
                }
                return;
            }
            Err(err) => Response::Error {
                error: err.to_string(),
            },
        };
        let mut out = serde_json::to_vec(&reply).unwrap_or_default();
        out.push(b'\n');
        if write.write_all(&out).await.is_err() {
            return;
        }
    }
}

/// The per-user endpoint: a socket in the runtime dir, or a named pipe where that is the transport.
fn runtime_dir() -> std::path::PathBuf {
    EnvKey::XdgRuntimeDir
        .path()
        .unwrap_or_else(std::env::temp_dir)
}

fn default_endpoint() -> String {
    let dir = runtime_dir();
    kernal_api::platform::ipc::EndpointAddressCandidates::new(
        Some("talos-searchd".into()),
        Some(dir.join("talos-searchd.sock")),
    )
    .select()
    .unwrap_or_else(|| "talos-searchd".into())
}

async fn hotkey_loop(chord: String, events: broadcast::Sender<DaemonEvent>) {
    let options = match Chord::parse(&chord)
        .and_then(|c| HotkeyOptions::new("talos-search", "Open talos search", c))
    {
        Ok(options) => options,
        Err(err) => return eprintln!("talos-searchd: bad hotkey {chord}: {err:?}"),
    };
    let mut handle = match HotkeyHandle::register(options).await {
        Ok(handle) => handle,
        Err(err) => return eprintln!("talos-searchd: hotkey {chord} unavailable: {err:?}"),
    };
    eprintln!("talos-searchd: hotkey {chord} registered");
    while handle.is_active() {
        if let Some(HotkeyEvent::Pressed) =
            handle.next_event_within(Duration::from_secs(3600)).await
        {
            let _ = events.send(DaemonEvent::Show);
        }
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> std::io::Result<()> {
    let mut endpoint = default_endpoint();
    let mut hotkey = Some("Meta+Space".to_owned());
    let mut vox_bin = "voxtype".to_owned();
    let mut browser = None;
    let mut go_links = golinks::default_links_path();
    let mut go_history = golinks::default_history_path();
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--endpoint" => endpoint = args.next().expect("--endpoint takes a value"),
            "--hotkey" => hotkey = Some(args.next().expect("--hotkey takes a chord")),
            "--no-hotkey" => hotkey = None,
            "--browser" => browser = Some(args.next().expect("--browser takes an app id")),
            "--vox" => vox_bin = args.next().expect("--vox takes a program"),
            "--go-links" => go_links = Some(args.next().expect("--go-links takes a file").into()),
            "--no-go-links" => go_links = None,
            "--go-history" => {
                go_history = Some(args.next().expect("--go-history takes a file").into())
            }
            "--no-go-history" => go_history = None,
            "--print-endpoint" => {
                println!("{endpoint}");
                return Ok(());
            }
            _ => {
                eprintln!(
                    "usage: talos-searchd [--endpoint E] [--hotkey CHORD | --no-hotkey] [--vox PROGRAM] [--browser APP_ID] [--go-links FILE | --no-go-links] [--go-history FILE | --no-go-history]"
                );
                std::process::exit(2);
            }
        }
    }
    let (events, _) = broadcast::channel(16);
    let state = Arc::new(State {
        apps: Mutex::new((Instant::now(), Vec::new())),
        events: events.clone(),
        browser,
        go: Mutex::new(golinks::GoLinks::new(go_links, go_history)),
        vox: Vox {
            bin: vox_bin,
            transcript: runtime_dir().join("talos-search-dictation.txt"),
        },
    });
    let endpoint = IpcEndpoint::new(endpoint)?;
    endpoint.retire()?;
    let listener = IpcAsyncListener::bind_owner_only(&endpoint)?;
    eprintln!("talos-searchd: listening on {}", endpoint.display());
    if let Some(chord) = hotkey {
        tokio::spawn(hotkey_loop(chord, events));
    }
    loop {
        let stream = listener.accept().await?;
        tokio::spawn(serve(stream, Arc::clone(&state)));
    }
}
