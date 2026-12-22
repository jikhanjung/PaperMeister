//! One window per user and settings folder: a second start shows the first, and ends.
//!
//! The first holds an OS lock on a file in the settings folder for as long as it runs, and
//! listens on a local port it writes beside it; a later start finds the lock taken, connects
//! to that port — the connection is the whole message — and ends. A lock left by a crash goes
//! with the process, so nothing stale stays behind.

use std::fs::File;
use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpListener, TcpStream};
use std::path::Path;
use std::time::Duration;

pub enum Start {
    /// This is the first: call `listen`.
    First(Option<(File, TcpListener)>),
    /// Another one runs, and has been told to show itself.
    Other,
}

pub fn claim(dir: &Path) -> Start {
    let _ = std::fs::create_dir_all(dir);
    let lock_path = dir.join("window.lock");
    let port_path = dir.join("window.port");
    let Ok(lock) = File::options()
        .create(true)
        .truncate(false)
        .write(true)
        .open(&lock_path)
    else {
        return Start::First(None);
    };
    match lock.try_lock() {
        Ok(()) => {
            let Ok(listener) = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)) else {
                return Start::First(None);
            };
            if let Ok(addr) = listener.local_addr()
                && let Ok(mut f) = File::create(&port_path)
            {
                let _ = write!(f, "{}", addr.port());
            }
            Start::First(Some((lock, listener)))
        }
        Err(_) => {
            let mut port = String::new();
            let told = File::open(&port_path)
                .and_then(|mut f| f.read_to_string(&mut port))
                .ok()
                .and_then(|_| port.trim().parse::<u16>().ok())
                .and_then(|p| {
                    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, p));
                    TcpStream::connect_timeout(&addr, Duration::from_millis(500)).ok()
                })
                .is_some();
            // Taken but not answering: start anyway rather than not at all.
            if told {
                Start::Other
            } else {
                Start::First(None)
            }
        }
    }
}

/// Each later start calls `show`. The lock is held for as long as the program runs.
pub fn listen(held: Option<(File, TcpListener)>, show: impl Fn() + Send + 'static) {
    let Some((lock, listener)) = held else { return };
    std::thread::spawn(move || {
        let _lock = lock;
        for stream in listener.incoming() {
            if stream.is_ok() {
                show();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    #[test]
    fn a_second_start_shows_the_first() {
        let dir = tempfile::tempdir().unwrap();
        let Start::First(held) = claim(dir.path()) else {
            panic!("the first is the first")
        };
        assert!(held.is_some());
        let (tx, rx) = mpsc::channel();
        listen(held, move || {
            let _ = tx.send(());
        });
        assert!(matches!(claim(dir.path()), Start::Other));
        rx.recv_timeout(Duration::from_secs(5)).expect("shown");
    }
}
