//! Python 后台协议的离线验证：桩模块冒充 `probatrix.desktop`，覆盖就绪、非法端口、
//! 非法凭据、提前退出、超时与 stdin 关闭后的优雅停机和超期强杀。全部走真实子进程管线，
//! 因此顺带实测了「子进程没有控制台」这一条验收点（桩里读 GetConsoleWindow）。
//! 就绪凭据只许出现在内存与 fragment：日志里必须看不到它。

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use super::*;

/// 桩模块：按环境变量选择行为；把自身 `GetConsoleWindow()` 结果写进 `PROBATRIX_STUB_OUT`。
const STUB_SOURCE: &str = r#"
import os, sys, time

def probe():
    out = os.environ.get("PROBATRIX_STUB_OUT")
    if not out:
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    except Exception:
        hwnd = -1
    with open(out, "w", encoding="utf-8") as handle:
        handle.write(str(hwnd))

probe()
mode = os.environ.get("PROBATRIX_STUB_MODE", "ready")
if mode == "ready":
    print("stub: 解释器=%s" % sys.executable)
    print("stub: 普通日志行，宿主应忽略")
    sys.stdout.write('PROBATRIX_READY {"port": 43210, "controller_token": "%s"}\n'
                     % ("A" * 43))
    sys.stdout.flush()
    sys.stdin.read()
    sys.exit(0)
elif mode == "bad_port":
    sys.stdout.write('PROBATRIX_READY {"port": 0, "controller_token": "%s"}\n'
                     % ("A" * 43))
    sys.stdout.flush()
    time.sleep(60)
elif mode == "bad_token":
    # 长度不对或含非 URL 安全字符的凭据都不能通过校验
    sys.stdout.write('PROBATRIX_READY {"port": 43210, "controller_token": "%s"}\n'
                     % os.environ.get("PROBATRIX_STUB_TOKEN", "short"))
    sys.stdout.flush()
    time.sleep(60)
elif mode == "no_token":
    sys.stdout.write('PROBATRIX_READY {"port": 43210}\n')
    sys.stdout.flush()
    time.sleep(60)
elif mode == "die":
    sys.stderr.write("模板目录不可用（桩）\n")
    sys.stderr.flush()
    sys.exit(3)
elif mode == "silent":
    time.sleep(60)
"#;

/// 改环境变量的用例串行执行：子进程会继承测试进程的环境。
static ENV_LOCK: Mutex<()> = Mutex::new(());

/// 用例失败会让锁中毒；后续用例仍应能继续跑，故统一取回内部守卫。
fn env_lock() -> std::sync::MutexGuard<'static, ()> {
    ENV_LOCK
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn stub_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("probatrix-stub-{}-{tag}", std::process::id()));
    let package = dir.join("probatrix");
    fs::create_dir_all(&package).expect("创建桩目录失败");
    fs::write(package.join("__init__.py"), "").expect("写桩包失败");
    fs::write(package.join("desktop.py"), STUB_SOURCE).expect("写桩模块失败");
    dir
}

fn python_exe() -> Option<PathBuf> {
    if let Some(path) = std::env::var_os("PROBATRIX_TEST_PYTHON") {
        return Some(PathBuf::from(path));
    }
    let search = std::env::var_os("PATH")?;
    std::env::split_paths(&search)
        .map(|entry| entry.join("python.exe"))
        .find(|candidate| candidate.is_file())
}

/// 桩配置：模板目录故意带中文与空格，顺带验证 argv 传递。
fn stub_config(stub: &Path) -> Option<Config> {
    let python = python_exe()?;
    let templates = stub.join("模板 目录");
    fs::create_dir_all(&templates).ok()?;
    Some(Config {
        python,
        templates,
        work_dir: stub.to_path_buf(),
    })
}

fn ready_host(stub: &Path) -> Arc<Host> {
    Arc::new(Host::new(Arc::new(Log::open(stub.join("app.log")))))
}

fn log_text(host: &Host) -> String {
    fs::read_to_string(host.log.path()).unwrap_or_default()
}

/// `secrets.token_urlsafe(32)` 的形态：43 个 URL 安全字符（含 `-` 与 `_`）。
const TOKEN: &str = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_abcXY";

#[test]
fn parse_ready_accepts_protocol_line() {
    let line = parse_ready(&format!(
        "PROBATRIX_READY {{\"port\":12345,\"controller_token\":\"{TOKEN}\"}}"
    ));
    let parsed = line
        .and_then(|parsed| parsed.ok())
        .expect("合法就绪行应通过");
    assert_eq!(parsed.port, 12345);
    assert_eq!(parsed.controller_token, TOKEN);
    assert_eq!(parsed.address(), "http://127.0.0.1:12345/");
    assert_eq!(parsed.fragment(), format!("probatrix-controller={TOKEN}"));

    // 字段顺序无关，前后空白与 CR 也要容忍
    let padded = parse_ready(&format!(
        "  PROBATRIX_READY   {{\"controller_token\": \"{TOKEN}\", \"port\": 65535}}  \r"
    ));
    let parsed = padded
        .and_then(|parsed| parsed.ok())
        .expect("前后空白应容忍");
    assert_eq!(parsed.port, 65535);
    assert_eq!(parsed.controller_token, TOKEN);
}

#[test]
fn parse_ready_rejects_bad_payloads() {
    let zero = parse_ready(&format!(
        "PROBATRIX_READY {{\"port\":0,\"controller_token\":\"{TOKEN}\"}}"
    ))
    .unwrap();
    assert!(zero.unwrap_err().contains("端口无效：0"));

    let too_big = parse_ready(&format!(
        "PROBATRIX_READY {{\"port\":70000,\"controller_token\":\"{TOKEN}\"}}"
    ))
    .unwrap();
    assert!(too_big.unwrap_err().contains("端口无效：70000"));

    let missing = parse_ready("PROBATRIX_READY {\"where\":1}").unwrap();
    assert!(missing.unwrap_err().contains("缺少 port 字段"));

    let broken = parse_ready("PROBATRIX_READY 不是 JSON").unwrap();
    assert!(broken.unwrap_err().contains("不是有效 JSON"));

    assert!(parse_ready("普通日志行").is_none());
}

#[test]
fn parse_ready_requires_url_safe_token() {
    // 缺凭据
    let absent = parse_ready("PROBATRIX_READY {\"port\":12345}").unwrap();
    assert!(absent.unwrap_err().contains("缺少 controller_token 字段"));

    // 太短：不是 token_urlsafe(32)
    let short =
        parse_ready("PROBATRIX_READY {\"port\":12345,\"controller_token\":\"abc\"}").unwrap();
    assert!(short.unwrap_err().contains("URL 安全字符"));

    // 太长
    let too_long = parse_ready(&format!(
        "PROBATRIX_READY {{\"port\":12345,\"controller_token\":\"{TOKEN}A\"}}"
    ))
    .unwrap();
    assert!(too_long.unwrap_err().contains("URL 安全字符"));

    // 含非 URL 安全字符（空格 / `+` / `/` / 中文），其余位置补足字符数
    for bad in ["AbC def", "AbC+Def", "AbC/Def", "AbC中文Def"] {
        let mut padded = bad.to_string();
        while padded.chars().count() < 43 {
            padded.push('a');
        }
        let err = parse_ready(&format!(
            "PROBATRIX_READY {{\"port\":12345,\"controller_token\":\"{padded}\"}}"
        ))
        .unwrap()
        .unwrap_err();
        assert!(err.contains("URL 安全字符"), "{bad} 应被拒绝：{err}");
    }

    // 不是字符串同样拒绝（这一条按「字段不合法」处理，文案仍点名该字段、不回显值）
    let number = parse_ready("PROBATRIX_READY {\"port\":12345,\"controller_token\":42}").unwrap();
    let err = number.unwrap_err();
    assert!(err.contains("controller_token"), "{err}");
}

#[test]
fn diagnostics_never_echo_the_token() {
    // 解析失败的中文原因会进日志与错误页：里面不得带凭据原文。
    let bad_port = parse_ready(&format!(
        "PROBATRIX_READY {{\"port\":0,\"controller_token\":\"{TOKEN}\"}}"
    ))
    .unwrap()
    .unwrap_err();
    assert!(
        !bad_port.contains(TOKEN),
        "错误文案不得回显凭据：{bad_port}"
    );

    let bad_token = parse_ready(&format!(
        "PROBATRIX_READY {{\"port\":12345,\"controller_token\":\"{TOKEN}A\"}}"
    ))
    .unwrap()
    .unwrap_err();
    assert!(
        !bad_token.contains(TOKEN),
        "错误文案不得回显凭据：{bad_token}"
    );
    assert!(bad_token.contains("不回显"));

    // 整个 JSON 不合法时连原文都不回显（原文里同样可能有凭据）
    let broken = parse_ready(&format!(
        "PROBATRIX_READY {{\"controller_token\":\"{TOKEN}\" 少了逗号}}"
    ))
    .unwrap()
    .unwrap_err();
    assert!(!broken.contains(TOKEN), "错误文案不得回显凭据：{broken}");
    assert!(broken.contains("不回显"));
}

#[test]
fn redact_ready_masks_only_the_token() {
    let line = format!("PROBATRIX_READY {{\"port\":12345,\"controller_token\":\"{TOKEN}\"}}");
    let masked = redact_ready(&line);
    assert!(!masked.contains(TOKEN), "日志行不得含凭据：{masked}");
    assert!(masked.contains("port\":12345"), "{masked}");
    assert!(masked.contains("已隐去"));

    // 非法就绪行同样整体隐去（里面也可能带着凭据）
    let broken = format!("PROBATRIX_READY {{\"controller_token\":\"{TOKEN}\"}}");
    let masked = redact_ready(&broken);
    assert!(!masked.contains(TOKEN));
    assert!(masked.contains("已隐去"));

    // 普通日志行原样返回，不受影响
    let plain = "stub: 普通日志行，宿主应忽略";
    assert_eq!(redact_ready(plain), plain);
}

#[test]
fn upstream_error_text_is_redacted() {
    // 导航失败等上游错误可能回显整条地址（含 fragment 里的凭据）：逐处替换。
    let text =
        format!("WebView navigate failed: http://127.0.0.1:12345/#probatrix-controller={TOKEN}");
    let redacted = redact(&text, TOKEN);
    assert!(!redacted.contains(TOKEN), "错误文本不得含凭据：{redacted}");
    assert!(redacted.contains("http://127.0.0.1:12345/"), "{redacted}");
    assert!(redacted.contains("已隐去"), "{redacted}");

    // 不含凭据的文本原样返回；空凭据不做替换
    assert_eq!(redact("普通错误", TOKEN), "普通错误");
    assert_eq!(redact(&text, ""), text);
}

#[test]
fn navigation_url_carries_the_token_in_fragment_only() {
    let info = ReadyInfo {
        port: 12345,
        controller_token: TOKEN.to_string(),
    };
    let url = navigation_url(&info).expect("地址应能构成");
    assert_eq!(url.scheme(), "http");
    assert_eq!(url.host_str(), Some("127.0.0.1"));
    assert_eq!(url.port(), Some(12345));
    assert_eq!(url.path(), "/");
    // 凭据只在 fragment 里，因此不会出现在 HTTP 请求行
    let fragment = format!("probatrix-controller={TOKEN}");
    assert_eq!(url.fragment(), Some(fragment.as_str()));
    assert!(url.as_str().contains("#probatrix-controller="));
}

#[test]
fn locate_prefers_env_overrides() {
    let base = stub_dir("locate-env");
    let python = base.join("自定义 python").join("python.exe");
    fs::create_dir_all(python.parent().unwrap()).unwrap();
    fs::write(&python, b"").unwrap();
    let templates = base.join("模板 目录");
    fs::create_dir_all(&templates).unwrap();

    let config = locate(&base.join("程序 目录"), |name| match name {
        "PROBATRIX_PYTHON" => Some(python.display().to_string()),
        "PROBATRIX_TEMPLATES" => Some(format!("  {}  ", templates.display())),
        _ => None,
    })
    .expect("环境变量覆盖应生效");
    assert_eq!(config.python, python);
    assert_eq!(config.templates, templates);
    assert_eq!(config.work_dir, base.join("程序 目录"));
}

#[test]
fn locate_reports_missing_pieces_and_relative_override() {
    let base = stub_dir("locate-missing");

    let no_python = locate(&base, |_| None).unwrap_err();
    assert!(no_python.contains("找不到 Python 运行环境"));
    assert!(no_python.contains("python\\python.exe"));

    fs::create_dir_all(base.join("python")).unwrap();
    fs::write(base.join("python").join("python.exe"), b"").unwrap();
    let no_templates = locate(&base, |_| None).unwrap_err();
    assert!(no_templates.contains("找不到计算模板目录"));
    assert!(no_templates.contains("examples"));

    let relative = locate(&base, |name| match name {
        "PROBATRIX_TEMPLATES" => Some("相对/模板".to_string()),
        _ => None,
    })
    .unwrap_err();
    assert!(
        relative.contains("PROBATRIX_TEMPLATES 必须是绝对路径"),
        "{relative}"
    );
}

#[test]
fn ready_then_graceful_shutdown_on_stdin_close() {
    let _guard = env_lock();
    let stub = stub_dir("ready");
    let Some(config) = stub_config(&stub) else {
        eprintln!("跳过：未找到 python.exe");
        return;
    };
    let probe = stub.join("console.txt");
    std::env::set_var("PYTHONPATH", &stub);
    std::env::set_var("PROBATRIX_STUB_MODE", "ready");
    std::env::set_var("PROBATRIX_STUB_OUT", &probe);

    let host = ready_host(&stub);
    let (ready, pid) = host.launch(&config).expect("桩后台应能启动");
    let outcome = host
        .wait_ready(ready, pid, Duration::from_secs(20))
        .expect("应读到就绪行");
    assert_eq!(outcome.port, 43210);
    assert_eq!(outcome.controller_token, "A".repeat(TOKEN_LEN));
    assert_eq!(
        navigation_url(&outcome).unwrap().fragment(),
        Some(format!("probatrix-controller={}", "A".repeat(TOKEN_LEN)).as_str())
    );

    // 子进程不持有任何控制台：这就是「连一闪的黑窗都没有」的可验证证据。
    let hwnd = fs::read_to_string(&probe).unwrap_or_default();
    assert_eq!(hwnd.trim(), "0", "子进程不应持有控制台窗口");

    let started = Instant::now();
    host.stop_child();
    assert!(
        started.elapsed() < SHUTDOWN_TIMEOUT,
        "关停应在期限内完成，实际 {:?}",
        started.elapsed()
    );
    let log = log_text(&host);
    // 真正跑起来的就是配置里那个解释器（本机验收用 PROBATRIX_TEST_PYTHON 指定的 3.12）。
    // 环境变量里写正斜杠、显示出来是反斜杠都算同一个解释器，故按统一分隔符比对。
    let interpreter = format!("解释器={}", config.python.display()).to_lowercase();
    let log_flat = log.to_lowercase().replace('/', "\\");
    assert!(
        log_flat.contains(&interpreter.replace('/', "\\")),
        "日志：{log}"
    );
    assert!(log.contains("已关闭后台 stdin"), "日志：{log}");
    assert!(log.contains("Python 后台已退出（pid="), "应优雅退出：{log}");
    assert!(log.contains("退出码 0"), "应优雅退出：{log}");
    assert!(!log.contains("强制终止"), "不应走到强制终止：{log}");
    // 凭据只有一个去处（主 WebView 的 fragment）：日志里连原文都看不到。
    assert!(
        !log.contains(&"A".repeat(TOKEN_LEN)),
        "日志不得含凭据：{log}"
    );
    assert!(
        log.contains("controller_token"),
        "就绪行应留痕但隐去凭据：{log}"
    );
    assert!(log.contains("已隐去"), "就绪行应留痕但隐去凭据：{log}");

    // 退出路径可能重复触发：再调一次也应安全。
    host.stop_child();
}

#[test]
fn early_exit_reports_exit_code() {
    let _guard = env_lock();
    let stub = stub_dir("die");
    let Some(config) = stub_config(&stub) else {
        eprintln!("跳过：未找到 python.exe");
        return;
    };
    std::env::set_var("PYTHONPATH", &stub);
    std::env::set_var("PROBATRIX_STUB_MODE", "die");
    std::env::remove_var("PROBATRIX_STUB_OUT");

    let host = ready_host(&stub);
    let (ready, pid) = host.launch(&config).expect("桩后台应能启动");
    let message = host
        .wait_ready(ready, pid, Duration::from_secs(20))
        .unwrap_err();
    assert!(message.contains("就绪前退出"), "实际：{message}");
    assert!(message.contains("退出码 3"), "实际：{message}");
    host.stop_child();
}

#[test]
fn startup_failure_recycles_without_blocking_error_page() {
    let _guard = env_lock();
    let stub = stub_dir("silent");
    let Some(config) = stub_config(&stub) else {
        eprintln!("跳过：未找到 python.exe");
        return;
    };
    std::env::set_var("PYTHONPATH", &stub);
    std::env::set_var("PROBATRIX_STUB_MODE", "silent");
    std::env::remove_var("PROBATRIX_STUB_OUT");

    let host = ready_host(&stub);
    let (ready, pid) = host.launch(&config).expect("桩后台应能启动");
    let message = host
        .wait_ready(ready, pid, Duration::from_secs(1))
        .unwrap_err();
    assert!(message.contains("超时"), "实际：{message}");

    // 启动失败走 recycle：不置 stopping，错误页才有机会显示。
    host.recycle();
    assert!(
        !host.stopping.load(std::sync::atomic::Ordering::SeqCst),
        "启动失败回收不应标记退出流程"
    );
    let log = log_text(&host);
    assert!(log.contains("强制终止"), "沉默的后台应被强制回收：{log}");
}

#[test]
fn invalid_port_is_reported() {
    let _guard = env_lock();
    let stub = stub_dir("bad-port");
    let Some(config) = stub_config(&stub) else {
        eprintln!("跳过：未找到 python.exe");
        return;
    };
    std::env::set_var("PYTHONPATH", &stub);
    std::env::set_var("PROBATRIX_STUB_MODE", "bad_port");
    std::env::remove_var("PROBATRIX_STUB_OUT");

    let host = ready_host(&stub);
    let (ready, pid) = host.launch(&config).expect("桩后台应能启动");
    let message = host
        .wait_ready(ready, pid, Duration::from_secs(20))
        .unwrap_err();
    assert!(message.contains("端口无效：0"), "实际：{message}");
    host.stop_child();
}

/// 桩后台给出非法凭据：宿主必须报中文原因，且原因里不能带凭据原文。
#[test]
fn invalid_token_is_reported_without_echo() {
    let _guard = env_lock();
    let stub = stub_dir("bad-token");
    let Some(config) = stub_config(&stub) else {
        eprintln!("跳过：未找到 python.exe");
        return;
    };
    std::env::set_var("PYTHONPATH", &stub);
    std::env::set_var("PROBATRIX_STUB_MODE", "bad_token");
    std::env::remove_var("PROBATRIX_STUB_OUT");
    std::env::set_var("PROBATRIX_STUB_TOKEN", "AbC+Def/ghi");
    let bad = "AbC+Def/ghi";

    let host = ready_host(&stub);
    let (ready, pid) = host.launch(&config).expect("桩后台应能启动");
    let message = host
        .wait_ready(ready, pid, Duration::from_secs(20))
        .unwrap_err();
    assert!(message.contains("controller_token"), "实际：{message}");
    assert!(message.contains("URL 安全字符"), "实际：{message}");
    assert!(!message.contains(bad), "诊断不得回显凭据：{message}");
    let log = log_text(&host);
    assert!(!log.contains(bad), "日志不得含凭据：{log}");
    host.stop_child();
}

/// 就绪行缺 controller_token：同样是错误，不能悄悄放行。
#[test]
fn missing_token_is_reported() {
    let _guard = env_lock();
    let stub = stub_dir("no-token");
    let Some(config) = stub_config(&stub) else {
        eprintln!("跳过：未找到 python.exe");
        return;
    };
    std::env::set_var("PYTHONPATH", &stub);
    std::env::set_var("PROBATRIX_STUB_MODE", "no_token");
    std::env::remove_var("PROBATRIX_STUB_OUT");
    std::env::remove_var("PROBATRIX_STUB_TOKEN");

    let host = ready_host(&stub);
    let (ready, pid) = host.launch(&config).expect("桩后台应能启动");
    let message = host
        .wait_ready(ready, pid, Duration::from_secs(20))
        .unwrap_err();
    assert!(
        message.contains("缺少 controller_token 字段"),
        "实际：{message}"
    );
    host.stop_child();
}
