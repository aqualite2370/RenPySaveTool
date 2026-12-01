fn main() {
    // Re-embed the Windows icon even when only the ICO changed.
    println!("cargo:rerun-if-changed=icons/icon.ico");
    tauri_build::build()
}
