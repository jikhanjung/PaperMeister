//! The server's API v1, as PaperMeister Sync uses it.

use std::collections::{HashMap, HashSet};
use std::fmt;
use std::io::Write;
use std::path::Path;
use std::time::{Duration, Instant};

use flate2::Compression;
use flate2::write::GzEncoder;
use serde_json::{Value, json};
use ureq::tls::{RootCerts, TlsConfig};

use crate::snapshot::SnapshotRequest;
use crate::{PARTIAL_PROTOCOL, PROTOCOL, VERSION};

/// Requests in general, a snapshot, an upload — as the Python client's.
const TIMEOUT: Duration = Duration::from_secs(60);
const SNAPSHOT_TIMEOUT: Duration = Duration::from_secs(600);
const UPLOAD_TIMEOUT: Duration = Duration::from_secs(1800);
/// An answer is JSON of at most this much (a big source's status lists its missing files).
const MAX_ANSWER: u64 = 256 * 1024 * 1024;

#[derive(Debug)]
pub enum Error {
    /// The server answered with an error: its status and body (`{error, detail}`).
    Server { status: u16, body: Value },
    /// No answer: no server at that address, a name that does not resolve, a timeout.
    Transport(ureq::Error),
    /// A local file could not be read.
    Io(std::io::Error),
}

impl Error {
    pub fn status(&self) -> Option<u16> {
        match self {
            Error::Server { status, .. } => Some(*status),
            _ => None,
        }
    }

    /// The server's error code (`mass_removal`, `not_found`, …), or empty.
    pub fn code(&self) -> &str {
        match self {
            Error::Server { body, .. } => body.get("error").and_then(Value::as_str).unwrap_or(""),
            _ => "",
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            // As the Python client's ServerError: "<status>[ <code>]: <detail>".
            Error::Server { status, body } => {
                let detail = match body {
                    Value::Object(m) => m
                        .get("detail")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_owned(),
                    Value::String(s) => s.chars().take(300).collect(),
                    other => other.to_string().chars().take(300).collect(),
                };
                let code = self.code();
                if code.is_empty() {
                    write!(f, "{status}: {detail}")
                } else {
                    write!(f, "{status} {code}: {detail}")
                }
            }
            Error::Transport(e) => write!(f, "{}: {e}", transport_kind(e)),
            Error::Io(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for Error {}

/// The kind in the words the Python client printed (requests' exception names).
fn transport_kind(e: &ureq::Error) -> &'static str {
    match e {
        ureq::Error::Timeout(_) => "Timeout",
        ureq::Error::HostNotFound | ureq::Error::ConnectionFailed | ureq::Error::Io(_) => {
            "ConnectionError"
        }
        _ => "RequestException",
    }
}

impl From<ureq::Error> for Error {
    fn from(e: ureq::Error) -> Self {
        Error::Transport(e)
    }
}

impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Self {
        Error::Io(e)
    }
}

pub type Result<T> = std::result::Result<T, Error>;

/// Windows: SChannel and its built-in roots. Elsewhere: rustls with the platform verifier.
pub(crate) fn tls_config() -> TlsConfig {
    let builder = TlsConfig::builder().root_certs(RootCerts::PlatformVerifier);
    #[cfg(windows)]
    let builder = builder.provider(ureq::tls::TlsProvider::NativeTls);
    builder.build()
}

/// What the server has of some hashes: the sha256s, and md5 → sha256.
#[derive(Debug, Default)]
pub struct Have {
    pub sha256: HashSet<String>,
    pub md5: HashMap<String, String>,
}

impl Have {
    pub fn knows(&self, id: &str) -> bool {
        self.sha256.contains(id) || self.md5.contains_key(id)
    }
}

#[derive(Clone)]
pub struct Server {
    /// `<server>/api/v1` — also what names the `sent` records.
    pub base: String,
    user: String,
    agent: ureq::Agent,
}

impl Server {
    /// The server answers at most this many hashes (both lists together) per lookup.
    pub const LOOKUP_BATCH: usize = 5000;

    pub fn new(base_url: &str, user_id: &str) -> Self {
        let config = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .user_agent(format!("PaperMeisterSync/{VERSION}"))
            // The OS trust store: TLS-intercepting networks (KOPRI) sign with a root that
            // only the OS trusts (devlog 093).
            .tls_config(tls_config())
            .build();
        Self {
            base: format!("{}/api/v1", base_url.trim_end_matches('/')),
            user: user_id.to_owned(),
            agent: config.into(),
        }
    }

    fn url(&self, path: &str) -> String {
        format!("{}/{path}", self.base)
    }

    fn answer(mut resp: ureq::http::Response<ureq::Body>) -> Result<Value> {
        let status = resp.status().as_u16();
        let bytes = resp
            .body_mut()
            .with_config()
            .limit(MAX_ANSWER)
            .read_to_vec()?;
        let body = serde_json::from_slice(&bytes)
            .unwrap_or_else(|_| Value::String(String::from_utf8_lossy(&bytes).into_owned()));
        if status >= 400 {
            return Err(Error::Server { status, body });
        }
        Ok(body)
    }

    fn get(&self, path: &str) -> Result<Value> {
        let (url, started) = (self.url(path), Instant::now());
        let sent = self
            .agent
            .get(&url)
            .header("X-PM-User", &self.user)
            .config()
            .timeout_global(Some(TIMEOUT))
            .build()
            .call();
        Self::answer(crate::logged("GET", &url, started, sent)?)
    }

    fn post_json(&self, path: &str, body: &Value) -> Result<Value> {
        let (url, started) = (self.url(path), Instant::now());
        let sent = self
            .agent
            .post(&url)
            .header("X-PM-User", &self.user)
            .header("Content-Type", "application/json")
            .config()
            .timeout_global(Some(TIMEOUT))
            .build()
            .send(body.to_string());
        Self::answer(crate::logged("POST", &url, started, sent)?)
    }

    pub fn me(&self) -> Result<Value> {
        self.get("me")
    }

    pub fn sources(&self) -> Result<Value> {
        self.get("sources")
    }

    pub fn register_source(&self, kind: &str, name: &str, external_id: &str) -> Result<Value> {
        self.post_json(
            "sources",
            &json!({"kind": kind, "name": name, "external_id": external_id}),
        )
    }

    pub fn source_status(&self, source_id: i64) -> Result<Value> {
        self.get(&format!("sources/{source_id}/status"))
    }

    pub fn snapshot(&self, source_id: i64, snap: &SnapshotRequest<'_>) -> Result<Value> {
        let json = serde_json::to_vec(snap).map_err(std::io::Error::other)?;
        let mut gz = GzEncoder::new(Vec::new(), Compression::default());
        gz.write_all(&json)?;
        let body = gz.finish()?;
        let protocol = if snap.partial {
            PARTIAL_PROTOCOL
        } else {
            PROTOCOL
        };
        let (url, started) = (
            self.url(&format!("sources/{source_id}/snapshot")),
            Instant::now(),
        );
        let sent = self
            .agent
            .put(&url)
            .header("X-PM-User", &self.user)
            .header("Content-Type", "application/json")
            .header("Content-Encoding", "gzip")
            .header("X-PMSync-Version", protocol.to_string())
            .config()
            .timeout_global(Some(SNAPSHOT_TIMEOUT))
            .build()
            .send(body);
        Self::answer(crate::logged("PUT", &url, started, sent)?)
    }

    /// Which of these the server has. Asked in batches — a whole library is more than one
    /// request may carry.
    pub fn lookup(&self, sha256: &[String], md5: &[String]) -> Result<Have> {
        let wanted: Vec<(bool, &String)> = sha256
            .iter()
            .map(|h| (true, h))
            .chain(md5.iter().map(|h| (false, h)))
            .collect();
        let mut have = Have::default();
        let chunks: Vec<&[(bool, &String)]> = if wanted.is_empty() {
            vec![&[]]
        } else {
            wanted.chunks(Self::LOOKUP_BATCH).collect()
        };
        for chunk in chunks {
            let sha: Vec<&String> = chunk.iter().filter(|(s, _)| *s).map(|(_, h)| *h).collect();
            let md: Vec<&String> = chunk.iter().filter(|(s, _)| !*s).map(|(_, h)| *h).collect();
            let got = self.post_json("blobs/lookup", &json!({"sha256": sha, "md5": md}))?;
            if let Some(list) = got.get("sha256").and_then(Value::as_array) {
                have.sha256
                    .extend(list.iter().filter_map(Value::as_str).map(str::to_owned));
            }
            if let Some(map) = got.get("md5").and_then(Value::as_object) {
                for (k, v) in map {
                    have.md5
                        .insert(k.clone(), v.as_str().unwrap_or("").to_owned());
                }
            }
        }
        Ok(have)
    }

    /// Stream the file; a multi-hundred-MB volume never sits in memory.
    pub fn put_blob(&self, sha256: &str, path: &Path) -> Result<Value> {
        let file = std::fs::File::open(path)?;
        let (url, started) = (self.url(&format!("blobs/{sha256}")), Instant::now());
        let sent = self
            .agent
            .put(&url)
            .header("X-PM-User", &self.user)
            .header("Content-Type", "application/pdf")
            .config()
            .timeout_global(Some(UPLOAD_TIMEOUT))
            .build()
            .send(file);
        Self::answer(crate::logged("PUT", &url, started, sent)?)
    }

    /// This program's own update (server 0.30+).
    pub fn sync_client(&self) -> Result<Value> {
        self.get("sync-client")
    }

    /// The installer of that version, streamed: `on_chunk` gets each piece and says whether
    /// to go on (false: stop, it is longer than offered).
    pub fn get_installer(
        &self,
        version: &str,
        mut on_chunk: impl FnMut(&[u8]) -> std::io::Result<bool>,
    ) -> Result<()> {
        let (url, started) = (
            self.url(&format!("sync-client/{version}/installer")),
            Instant::now(),
        );
        let sent = self
            .agent
            .get(&url)
            .header("X-PM-User", &self.user)
            .config()
            .timeout_global(Some(UPLOAD_TIMEOUT))
            .build()
            .call();
        let mut resp = crate::logged("GET", &url, started, sent)?;
        if resp.status().as_u16() >= 400 {
            return Self::answer(resp).map(|_| ());
        }
        let mut reader = resp.body_mut().with_config().reader();
        let mut buf = vec![0u8; 1 << 18];
        loop {
            let n = std::io::Read::read(&mut reader, &mut buf)?;
            if n == 0 || !on_chunk(&buf[..n])? {
                return Ok(());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_server_error_reads_as_the_python_one() {
        let e = Error::Server {
            status: 401,
            body: json!({"detail": "unknown user ID"}),
        };
        assert_eq!(e.to_string(), "401: unknown user ID");
        let e = Error::Server {
            status: 409,
            body: json!({"error": "mass_removal", "detail": "would remove 9"}),
        };
        assert_eq!(
            (e.to_string().as_str(), e.code()),
            ("409 mass_removal: would remove 9", "mass_removal")
        );
        let e = Error::Server {
            status: 502,
            body: Value::String("x".repeat(400)),
        };
        assert_eq!(e.to_string().len(), "502: ".len() + 300);
    }

    #[test]
    fn the_base_has_no_doubled_slash() {
        assert_eq!(
            Server::new("http://h/PaperMeister/", "a").base,
            "http://h/PaperMeister/api/v1"
        );
    }
}
