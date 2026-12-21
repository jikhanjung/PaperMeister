//! `pmsync` — the command line. Same commands and options as the Python pmsync 0.5
//! (server/syncclient/pmsync/cli.py); R0 has the shape and `--version` only.

use std::process::ExitCode;

use clap::{Parser, Subcommand};

#[derive(Parser)]
#[command(name = "pmsync", about = "PaperMeister Sync", version = pmsync::VERSION)]
struct Cli {
    #[arg(short, long)]
    verbose: bool,
    #[command(subcommand)]
    cmd: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Remember the server and the user id, and check them
    Login {
        #[arg(long)]
        server: Option<String>,
        #[arg(long)]
        user: String,
    },
    /// Add a PDF folder as a source
    AddFolder {
        path: String,
        #[arg(long)]
        name: Option<String>,
    },
    /// Add a Zotero library as a source
    AddZotero {
        /// Zotero user library id
        #[arg(long)]
        library: String,
        /// Zotero API key
        #[arg(long)]
        key: String,
        #[arg(long, default_value = "Zotero")]
        name: String,
        /// local Zotero data folder (with storage/), to skip downloads
        #[arg(long)]
        zotero_dir: Option<String>,
        /// only this collection (key or name) and those under it; repeat for more. Default: all
        #[arg(long)]
        collection: Vec<String>,
    },
    /// List the sources
    Sources,
    /// Send the sources to the server
    Sync {
        #[arg(long)]
        source: Option<String>,
        #[arg(long)]
        dry_run: bool,
        #[arg(long)]
        allow_mass_removal: bool,
        #[arg(long, default_value_t = 3)]
        workers: u32,
    },
    /// Keep watching the sources and send new PDFs
    Watch {
        #[arg(long)]
        source: Option<String>,
        /// seconds between looks at a folder
        #[arg(long)]
        every: Option<u64>,
        /// hold more new PDFs at once than this (0: no limit)
        #[arg(long)]
        max_new: Option<u32>,
    },
    /// What the server holds for each source
    Status {
        #[arg(long)]
        source: Option<String>,
    },
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    let _ = cli.verbose;
    let name = match cli.cmd {
        Command::Login { .. } => "login",
        Command::AddFolder { .. } => "add-folder",
        Command::AddZotero { .. } => "add-zotero",
        Command::Sources => "sources",
        Command::Sync { .. } => "sync",
        Command::Watch { .. } => "watch",
        Command::Status { .. } => "status",
    };
    eprintln!(
        "{}: '{name}' is not in this build yet",
        pmsync::version_line()
    );
    ExitCode::from(2)
}
