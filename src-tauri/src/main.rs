//! Probatrix 桌面宿主（Windows / Tauri 2）。
//!
//! 宿主打开窗口，以无窗口方式启动 Python 后台，就绪后将 WebView 指到
//! `http://127.0.0.1:<port>/`，退出时回收后台。界面与计算由 Vue + FastAPI 承担。
//!
//! 发布版使用 Windows 图形子系统（`windows_subsystem = "windows"`），副产物是没有任何
//! 控制台窗口：本进程自身不分配控制台，子进程用 `CREATE_NO_WINDOW` 同样不分配。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod host;
mod logging;
mod ui;

use std::path::{Path, PathBuf};
use std::sync::Arc;

use tauri::{ipc::CapabilityBuilder, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};
use windows::Win32::Graphics::Dwm::{
    DwmSetWindowAttribute, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
};

use crate::host::{Host, ReadyInfo, Startup};
use crate::logging::Log;

/// 宿主创建的 WebView 窗口标签。
const WINDOW_LABEL: &str = "main";

/// 默认工作窗口尺寸，给顶栏操作和两列工作区留出空间。
const WINDOW_WIDTH: f64 = 1536.0;
const WINDOW_HEIGHT: f64 = 846.0;

/// 交给 Tauri 全局状态：退出事件里靠它拿回同一个 Host（从而只回收自己的子进程）。
struct HostState(Arc<Host>);

fn main() {
    let app = tauri::Builder::default()
        .setup(|app| {
            let log = Arc::new(open_log(app.handle()));
            log.write("host", "==== Probatrix 桌面宿主启动 ====");

            let exe_dir = exe_dir(&log);
            log.write("host", &format!("程序目录：{}", exe_dir.display()));

            // 先建窗口并载入本机启动页：Python 起来之前用户看到的是这一步。
            let window =
                WebviewWindowBuilder::new(app, WINDOW_LABEL, WebviewUrl::App("index.html".into()))
                    .title("Probatrix")
                    .inner_size(WINDOW_WIDTH, WINDOW_HEIGHT)
                    .min_inner_size(960.0, 640.0)
                    .center()
                    // 保留 tao 的完整无装饰窗口缩放边，外框由 Windows 合成。
                    .shadow(false)
                    .build()?;

            // 自绘顶栏的窗口也使用 Windows 11 的标准圆角。旧系统会忽略此偏好。
            if let Ok(hwnd) = window.hwnd() {
                let _ = unsafe {
                    DwmSetWindowAttribute(
                        hwnd,
                        DWMWA_WINDOW_CORNER_PREFERENCE,
                        std::ptr::from_ref(&DWMWCP_ROUND).cast(),
                        std::mem::size_of_val(&DWMWCP_ROUND) as u32,
                    )
                };
            }

            let host = Arc::new(Host::new(Arc::clone(&log)));
            app.manage(HostState(Arc::clone(&host)));

            Host::start(&host, exe_dir, {
                let window = window.clone();
                let log = Arc::clone(&log);
                move |outcome| match outcome {
                    Startup::Ready { info } => show_app(&window, &log, &info),
                    Startup::Failed { message } => ui::show_error(&window, &message, log.path()),
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("无法初始化 Probatrix 窗口");

    app.run(|app_handle, event| match event {
        // 关窗或主动退出时回收 Python；stop_child 可重复调用，Exit 只是兜底。
        RunEvent::ExitRequested { .. } | RunEvent::Exit => shutdown(app_handle),
        _ => {}
    });
}

/// 启动页保留系统窗口边框。主页面挂载后，用本次实例的窗口权限切换到自绘顶栏。
///
/// 导航地址带一个 fragment（`#probatrix-controller=<token>`）：凭据因此不进任何 HTTP 请求，
/// 只交给页面本体，由前端读取后立即清掉。日志与错误提示里只出现不带 fragment 的地址。
fn show_app(window: &tauri::WebviewWindow, log: &Log, info: &ReadyInfo) {
    // 能力授权按「来源」匹配，fragment 不参与，故这里传不带凭据的地址。
    let address = info.address();
    let url = match host::navigation_url(info) {
        Ok(url) => url,
        Err(message) => {
            log.write("host", &message);
            ui::show_error(window, &message, log.path());
            return;
        }
    };
    let controls = CapabilityBuilder::new("main-window-controls")
        .local(false)
        .webview(WINDOW_LABEL)
        .remote(address.clone())
        .permission("core:window:allow-set-decorations")
        .permission("core:window:allow-is-maximized")
        .permission("core:window:allow-start-dragging")
        .permission("core:window:allow-start-resize-dragging")
        .permission("core:window:allow-internal-toggle-maximize")
        .permission("core:window:allow-toggle-maximize")
        .permission("core:window:allow-minimize")
        .permission("core:window:allow-close");
    let token = info.controller_token.clone();
    if let Err(err) = window.app_handle().add_capability(controls) {
        log.write(
            "host",
            &format!(
                "无法启用自绘顶栏：{}",
                host::redact(&err.to_string(), &token)
            ),
        );
    }
    log.write("host", &format!("载入界面：{address}"));
    if let Err(err) = window.navigate(url) {
        // 上游错误可能回显整条导航地址（含 fragment 里的凭据）：先按凭据替换再记日志与报错。
        let message = format!(
            "无法载入界面地址 {address}：{}",
            host::redact(&err.to_string(), &token)
        );
        log.write("host", &message);
        ui::show_error(window, &message, log.path());
    }
}

fn shutdown(app_handle: &tauri::AppHandle) {
    if let Some(state) = app_handle.try_state::<HostState>() {
        state.0.stop_child();
    }
}

/// 日志固定落在应用日志目录；取不到时退到临时目录，保证诊断信息不丢。
fn open_log(app_handle: &tauri::AppHandle) -> Log {
    let dir = app_handle
        .path()
        .app_log_dir()
        .unwrap_or_else(|_| std::env::temp_dir().join("Probatrix").join("logs"));
    Log::open(dir.join("probatrix-desktop.log"))
}

fn exe_dir(log: &Log) -> PathBuf {
    match std::env::current_exe() {
        Ok(path) => path
            .parent()
            .map(Path::to_path_buf)
            .unwrap_or_else(|| PathBuf::from(".")),
        Err(err) => {
            log.write("host", &format!("无法确定程序路径：{err}"));
            PathBuf::from(".")
        }
    }
}
