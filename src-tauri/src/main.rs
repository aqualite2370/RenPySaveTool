#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::Write;
use std::process::{Command, Stdio};
use tauri::Manager;

#[tauri::command]
async fn core(app: tauri::AppHandle, request: serde_json::Value) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let resource = app.path().resource_dir().map_err(|e| e.to_string())?.join("renpy-save-core.exe");
        let mut command = if resource.exists() {
            Command::new(resource)
        } else if cfg!(debug_assertions) {
            let mut c = Command::new(std::env::var("RENPY_SAVE_PYTHON").unwrap_or_else(|_| "python".into()));
            c.arg(std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../core/renpy_core.py"));
            c
        } else {
            return Err("未找到 renpy-save-core.exe，请重新安装应用。".into());
        };
        #[cfg(windows)] {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let app_dir = if cfg!(debug_assertions) { std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..") }
            else { std::env::current_exe().map_err(|e| e.to_string())?.parent().ok_or("Missing executable directory")?.to_path_buf() };
        let mut child = command.env("PYTHONIOENCODING", "utf-8").env("RENPY_SAVE_APP_DIR", app_dir)
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped())
            .spawn().map_err(|e| format!("无法启动存档核心：{e}"))?;
        let data = serde_json::to_vec(&request).map_err(|e| e.to_string())?;
        child.stdin.take().ok_or("无法打开核心输入")?.write_all(&data).map_err(|e| e.to_string())?;
        let output = child.wait_with_output().map_err(|e| e.to_string())?;
        serde_json::from_slice(&output.stdout).map_err(|_| String::from_utf8_lossy(&output.stderr).into_owned())
    }).await.map_err(|e| e.to_string())?
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![core])
        .run(tauri::generate_context!())
        .expect("Ren'Py 存档工具启动失败");
}
