//! Where PaperMeister Sync keeps its settings and caches (R02 convention), and the
//! settings themselves.
//!
//! - `preferences.json` (server, user ID, sources — Zotero keys in plain text, as on the
//!   desktop) in the OS config location: `<config>/PaleoBytes/PaperMeisterSync/`.
//! - caches (file hashes, Zotero, what was sent) in `~/PaleoBytes/PaperMeisterSync/`.
//!
//! `PMSYNC_CONFIG_DIR` / `PMSYNC_DATA_DIR` name either directory outright (tests).
//!
//! **The same files as the Python pmsync 0.5**: someone updating from 0.5 keeps their
//! sources and server ids. Keys this version does not know are kept as they were, so the
//! Python client (the desktop app's) can still use the same file.

use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

pub const COMPANY: &str = "PaleoBytes";
pub const PROGRAM: &str = "PaperMeisterSync";
/// The lab's server — the address the window starts with and `login` uses unless told.
pub const DEFAULT_SERVER: &str = "http://172.16.116.98/PaperMeister";

/// Python's `platformdirs.user_config_dir()`: `%LOCALAPPDATA%` on Windows,
/// `~/Library/Application Support` on macOS, `$XDG_CONFIG_HOME` or `~/.config` elsewhere.
pub fn config_dir() -> PathBuf {
    match std::env::var_os("PMSYNC_CONFIG_DIR").filter(|v| !v.is_empty()) {
        Some(dir) => PathBuf::from(dir),
        None => dirs::config_local_dir()
            .unwrap_or_else(|| home().join(".config"))
            .join(COMPANY)
            .join(PROGRAM),
    }
}

pub fn data_dir() -> PathBuf {
    match std::env::var_os("PMSYNC_DATA_DIR").filter(|v| !v.is_empty()) {
        Some(dir) => PathBuf::from(dir),
        None => home().join(COMPANY).join(PROGRAM),
    }
}

fn home() -> PathBuf {
    dirs::home_dir().unwrap_or_else(|| PathBuf::from("."))
}

pub fn prefs_path() -> PathBuf {
    config_dir().join("preferences.json")
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct SourceConfig {
    pub name: String,
    /// `directory` | `zotero`
    pub kind: String,
    /// directory: the folder
    pub path: String,
    /// zotero: user library id
    pub library_id: String,
    /// zotero
    pub api_key: String,
    /// zotero: local data folder (`storage/`), optional
    pub zotero_dir: String,
    /// zotero: a folder laid out like Zotero's `storage/` (`<attachment key>/<file>`) —
    /// the desktop app's `pdf_cache`. Optional.
    pub storage_dir: String,
    /// zotero: only these collections (keys or names) and everything under them;
    /// empty = the whole library.
    pub collections: Vec<String>,
    /// zotero: the chosen collections' names, for showing (0.6.1: the window chooses by key,
    /// which survives a rename). Not written when empty, so older files stay as they were;
    /// 0.5 skips it.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub collection_names: Vec<String>,
    /// The server's id for this source, once registered.
    pub server_id: Option<i64>,
    /// Keys this version does not know, kept as they were.
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

impl SourceConfig {
    pub fn directory(name: &str, path: &str) -> Self {
        Self {
            name: name.to_owned(),
            kind: "directory".to_owned(),
            path: path.to_owned(),
            ..Self::default()
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Preferences {
    pub server: String,
    pub user_id: String,
    pub sources: Vec<SourceConfig>,
    /// The window's: `ko` | `en`; empty = the OS locale's.
    pub language: String,
    /// The window's: look for new PDFs by itself.
    pub watch: bool,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

impl Preferences {
    pub fn source(&self, name: &str) -> Option<&SourceConfig> {
        self.sources.iter().find(|s| s.name == name)
    }

    pub fn source_mut(&mut self, name: &str) -> Option<&mut SourceConfig> {
        self.sources.iter_mut().find(|s| s.name == name)
    }
}

pub fn load() -> io::Result<Preferences> {
    load_from(&prefs_path())
}

pub fn load_from(path: &Path) -> io::Result<Preferences> {
    match std::fs::read(path) {
        Ok(bytes) => serde_json::from_slice(&bytes).map_err(|e| {
            io::Error::new(
                io::ErrorKind::InvalidData,
                format!("{}: {e}", path.display()),
            )
        }),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Preferences::default()),
        Err(e) => Err(e),
    }
}

pub fn save(prefs: &Preferences) -> io::Result<()> {
    save_to(prefs, &prefs_path())
}

/// Through a temporary file and a rename, so a crash never leaves half a file.
pub fn save_to(prefs: &Preferences, path: &Path) -> io::Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let text = serde_json::to_string_pretty(prefs).map_err(io::Error::other)?;
    write_replace(path, text.as_bytes())
}

/// JSON as Python's `json.dumps(value, ensure_ascii=False)` writes it: `", "` and `": "`
/// between, keys in the order they came. The `sent/` records and the Zotero cache are
/// written so, byte for byte the files the Python pmsync 0.5 writes.
pub fn python_json<T: Serialize + ?Sized>(value: &T) -> io::Result<Vec<u8>> {
    struct Py;
    impl serde_json::ser::Formatter for Py {
        fn begin_array_value<W: ?Sized + io::Write>(
            &mut self,
            w: &mut W,
            first: bool,
        ) -> io::Result<()> {
            if first { Ok(()) } else { w.write_all(b", ") }
        }
        fn begin_object_key<W: ?Sized + io::Write>(
            &mut self,
            w: &mut W,
            first: bool,
        ) -> io::Result<()> {
            if first { Ok(()) } else { w.write_all(b", ") }
        }
        fn begin_object_value<W: ?Sized + io::Write>(&mut self, w: &mut W) -> io::Result<()> {
            w.write_all(b": ")
        }
    }
    let mut out = Vec::new();
    let mut ser = serde_json::Serializer::with_formatter(&mut out, Py);
    value.serialize(&mut ser).map_err(io::Error::other)?;
    Ok(out)
}

/// Write `<path minus extension>.tmp`, then rename it over `path` (Python's
/// `p.with_suffix('.tmp')` + `os.replace`).
pub fn write_replace(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, bytes)?;
    std::fs::rename(&tmp, path)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// What the Python 0.5 writes (`json.dumps(asdict(prefs), indent=2, ensure_ascii=False)`).
    const PY05: &str = r#"{
  "server": "http://172.16.116.98/PaperMeister",
  "user_id": "alice",
  "sources": [
    {
      "name": "논문",
      "kind": "directory",
      "path": "D:\\Papers",
      "library_id": "",
      "api_key": "",
      "zotero_dir": "",
      "storage_dir": "",
      "collections": [],
      "server_id": 12
    },
    {
      "name": "Zotero",
      "kind": "zotero",
      "path": "",
      "library_id": "123",
      "api_key": "k",
      "zotero_dir": "",
      "storage_dir": "",
      "collections": ["Trilobites"],
      "server_id": null,
      "later_field": {"a": 1}
    }
  ],
  "language": "ko",
  "watch": true,
  "window": [10, 20]
}"#;

    #[test]
    fn reads_what_python_wrote_and_keeps_what_it_does_not_know() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("preferences.json");
        std::fs::write(&path, PY05).unwrap();
        let mut prefs = load_from(&path).unwrap();
        assert_eq!(prefs.user_id, "alice");
        assert!(prefs.watch);
        assert_eq!(prefs.source("논문").unwrap().server_id, Some(12));
        assert_eq!(prefs.source("Zotero").unwrap().collections, ["Trilobites"]);

        prefs.source_mut("Zotero").unwrap().server_id = Some(13);
        save_to(&prefs, &path).unwrap();
        let written: Value =
            serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        let mut expected: Value = serde_json::from_str(PY05).unwrap();
        expected["sources"][1]["server_id"] = Value::from(13);
        assert_eq!(written, expected);
        assert!(!path.with_extension("tmp").exists());
    }

    #[test]
    fn json_is_written_as_python_writes_it() {
        let v: Value =
            serde_json::from_str(r#"{"b": [1, "한", null], "a": {"x": 1.5, "y": true}}"#).unwrap();
        assert_eq!(
            String::from_utf8(python_json(&v).unwrap()).unwrap(),
            r#"{"b": [1, "한", null], "a": {"x": 1.5, "y": true}}"#
        );
    }

    #[test]
    fn no_file_is_empty_preferences() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(
            load_from(&dir.path().join("none.json")).unwrap(),
            Preferences::default()
        );
    }

    #[test]
    fn missing_keys_take_their_defaults() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("p.json");
        std::fs::write(
            &path,
            r#"{"server": "s", "sources": [{"name": "a", "kind": "directory"}]}"#,
        )
        .unwrap();
        let prefs = load_from(&path).unwrap();
        assert_eq!(prefs.sources[0].server_id, None);
        assert_eq!(prefs.language, "");
    }
}
