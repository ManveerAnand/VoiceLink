use super::*;
use std::collections::{HashMap, HashSet};
use std::fs;
use std::os::windows::fs::symlink_file;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};

struct TempDir(PathBuf);

impl TempDir {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        loop {
            let id = NEXT.fetch_add(1, Ordering::Relaxed);
            let dir = std::env::temp_dir().join(format!("VoiceLink test {}-{id}", std::process::id()));
            match fs::create_dir(&dir) {
                Ok(()) => return Self(dir),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => panic!("Could not create {}: {e}", dir.display()),
            }
        }
    }

    fn config(&self) -> AppConfig {
        AppConfig {
            data_dir: self.0.to_str().unwrap().to_owned(),
            ..AppConfig::default()
        }
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn write_file(path: &Path, data: &[u8]) {
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, data).unwrap();
}

#[test]
fn config_defaults() {
    let cfg = AppConfig::default();
    let base = std::env::var_os("ProgramData").unwrap_or_else(|| r"C:\ProgramData".into());
    assert_eq!(cfg.data_dir(), PathBuf::from(base).join("VoiceLink"));
    assert_eq!(cfg.server_port, 7860);
    assert_eq!(cfg.qwen3_model_tier, "standard");
    assert!(!cfg.auto_start && !cfg.qwen3_enabled && !cfg.qwen3_installed);
    assert!(cfg.removed_voices.is_empty() && cfg.favorite_voices.is_empty());
}

#[test]
fn old_config_preserves_settings_and_defaults_voice_lists() {
    let cfg: AppConfig = serde_json::from_str(r#"{
        "data_dir": "D:/Speech", "server_port": 8123, "auto_start": true,
        "qwen3_enabled": true, "qwen3_model_tier": "full", "qwen3_installed": true
    }"#).unwrap();
    assert_eq!(cfg.data_dir, "D:/Speech");
    assert_eq!(cfg.server_port, 8123);
    assert_eq!(cfg.qwen3_model_tier, "full");
    assert!(cfg.auto_start && cfg.qwen3_enabled && cfg.qwen3_installed);
    assert!(cfg.removed_voices.is_empty() && cfg.favorite_voices.is_empty());
}

#[test]
fn partial_config_uses_defaults_and_ignores_unknown_fields() {
    let cfg: AppConfig = serde_json::from_str(r#"{"data_dir":"D:/Speech","future_setting":42}"#).unwrap();
    let expected = AppConfig { data_dir: "D:/Speech".into(), ..AppConfig::default() };
    assert_eq!(serde_json::to_value(cfg).unwrap(), serde_json::to_value(expected).unwrap());
}

#[test]
fn marker_requires_matching_version_ignoring_whitespace() {
    let tmp = TempDir::new();
    let path = tmp.0.join("version");
    assert!(!marker_matches(&path, "2"));
    for (contents, matches) in [("2", true), ("2  \r\n", true), ("20", false)] {
        fs::write(&path, contents).unwrap();
        assert_eq!(marker_matches(&path, "2"), matches, "{contents:?}");
    }
}

#[test]
fn python_environment_uses_configured_data_dir() {
    let tmp = TempDir::new();
    let mut cfg = tmp.config();
    cfg.qwen3_model_tier = "full".into();
    let env: HashMap<_, _> = data_env(&cfg).into_iter().collect();
    assert_eq!(hf_home(&cfg), tmp.0.join("models/hf"));
    for (key, relative) in [
        ("HF_HOME", "models/hf"), ("PIP_CACHE_DIR", "cache/pip"),
        ("TEMP", "tmp"), ("TMP", "tmp"), ("VOICELINK_DATA_DIR", ""),
    ] {
        let actual = Path::new(&env[key]);
        assert_eq!(actual, tmp.0.join(relative), "{key}");
        assert!(actual.is_dir(), "{key}");
    }
    assert_eq!(fs::read_to_string(tmp.0.join(".qwen3_tier")).unwrap(), "full");
}

#[test]
fn tier_selects_expected_repos() {
    let standard = ["Qwen3-TTS-Tokenizer-12Hz", "Qwen3-TTS-12Hz-0.6B-Base", "Qwen3-TTS-12Hz-0.6B-CustomVoice"];
    let full = ["Qwen3-TTS-Tokenizer-12Hz", "Qwen3-TTS-12Hz-1.7B-Base", "Qwen3-TTS-12Hz-1.7B-CustomVoice", "Qwen3-TTS-12Hz-1.7B-VoiceDesign"];
    assert_eq!(qwen3_repos("standard"), &standard);
    assert_eq!(qwen3_repos("full"), &full);
    assert_eq!(qwen3_repos("unknown"), &standard);
}

#[test]
fn removal_prefix_matches_every_downloaded_repo() {
    for tier in ["standard", "full"] {
        for repo in qwen3_repos(tier) {
            assert!(format!("models--Qwen--{repo}").starts_with(QWEN3_REPO_PREFIX), "{tier}: {repo}");
        }
    }
}

#[test]
fn models_require_complete_weights_for_every_repo_in_tier() {
    let tmp = TempDir::new();
    let cfg = tmp.config();
    let hub = tmp.0.join("models/hf/hub");
    for tier in ["standard", "full"] {
        let mut weights = Vec::new();
        for repo in qwen3_repos(tier) {
            let snapshots = hub.join(format!("models--Qwen--{repo}")).join("snapshots");
            write_file(&snapshots.join("old/model.safetensors.incomplete"), b"");
            let path = snapshots.join("current/model.safetensors");
            write_file(&path, b"weights");
            weights.push(path);
        }
        assert!(qwen3_models_ok(&cfg, tier), "{tier}");
        for path in weights {
            fs::remove_file(&path).unwrap();
            assert!(!qwen3_models_ok(&cfg, tier), "{} missing", path.display());
            write_file(&path, b"weights");
        }
    }
}

#[test]
fn runtime_requires_current_marker_and_installed_package() {
    let tmp = TempDir::new();
    let cfg = tmp.config();
    let marker = tmp.0.join(".qwen3_runtime");
    let package = tmp.0.join("python/Lib/site-packages/faster_qwen3_tts");
    fs::write(&marker, QWEN3_RUNTIME_VERSION).unwrap();
    assert!(!qwen3_runtime_ok(&cfg));
    fs::create_dir_all(package).unwrap();
    fs::remove_file(&marker).unwrap();
    assert!(!qwen3_runtime_ok(&cfg));
    fs::write(&marker, "stale").unwrap();
    assert!(!qwen3_runtime_ok(&cfg));
    fs::write(&marker, QWEN3_RUNTIME_VERSION).unwrap();
    assert!(qwen3_runtime_ok(&cfg));
}

#[test]
fn removal_selects_only_exclusive_in_cache_blobs() {
    let tmp = TempDir::new();
    let cfg = tmp.config();
    let hub = tmp.0.join("models/hf/hub");
    let qwen = hub.join("models--Qwen--Qwen3-TTS-12Hz-0.6B-Base/snapshots/rev");
    let kokoro = hub.join("models--hexgrad--Kokoro-82M/snapshots/rev");
    let other = hub.join("models--other--model/snapshots/rev");
    let exclusive = hub.join("blobs/tts");
    let shared = hub.join("blobs/shared");
    let voice = hub.join("blobs/kokoro");
    let sibling = tmp.0.join("models/hf/hub-backup/weights");
    let outside = tmp.0.join("personal/weights");
    let local = qwen.join("config.json");
    for p in [&exclusive, &shared, &voice, &sibling, &outside, &local] {
        write_file(p, b"fixture");
    }
    fs::create_dir_all(&kokoro).unwrap();
    fs::create_dir_all(&other).unwrap();
    for (target, link) in [
        (&exclusive, qwen.join("model.safetensors")), (&exclusive, qwen.join("alias")),
        (&shared, qwen.join("tokenizer")), (&shared, other.join("tokenizer")),
        (&voice, kokoro.join("voice")), (&outside, qwen.join("external")),
        (&sibling, qwen.join("backup")),
    ] {
        symlink_file(target, link).expect("the Windows runner must allow file symlinks");
    }

    let mut targets = HashSet::new();
    collect_targets(qwen.parent().unwrap(), &mut targets);
    let resolved = [&exclusive, &shared, &outside, &sibling, &local].map(|p| fs::canonicalize(p).unwrap());
    assert_eq!(targets, HashSet::from(resolved));
    assert_eq!(qwen3_shared_blobs(&cfg), vec![fs::canonicalize(exclusive).unwrap()]);
}

#[test]
fn removal_includes_qwen_models_and_incomplete_download_locks() {
    let tmp = TempDir::new();
    let cfg = tmp.config();
    let hub = tmp.0.join("models/hf/hub");
    let model = hub.join("models--Qwen--Qwen3-TTS-12Hz-0.6B-Base");
    let lock = hub.join(".locks/models--Qwen--Qwen3-TTS-12Hz-1.7B-VoiceDesign");
    for path in [&model, &lock, &hub.join("models--hexgrad--Kokoro-82M"),
                 &hub.join(".locks/models--hexgrad--Kokoro-82M"), &hub.join("blobs")] {
        fs::create_dir_all(path).unwrap();
    }
    assert_eq!(qwen3_model_dirs(&cfg).into_iter().collect::<HashSet<_>>(), [model, lock].into());
}

#[test]
fn removal_preserves_other_qwen_products() {
    let tmp = TempDir::new();
    let cfg = tmp.config();
    let hub = tmp.0.join("models/hf/hub");
    let snapshot = hub.join("models--Qwen--Qwen2.5-0.5B/snapshots/rev");
    let blob = hub.join("blobs/other-model");
    write_file(&blob, b"unrelated weights");
    fs::create_dir_all(&snapshot).unwrap();
    symlink_file(&blob, snapshot.join("model.safetensors")).unwrap();
    assert_eq!((qwen3_model_dirs(&cfg), qwen3_shared_blobs(&cfg)), (vec![], vec![]));
}

#[test]
fn removal_includes_only_installed_qwen_python_packages() {
    let tmp = TempDir::new();
    let cfg = tmp.config();
    let sp = tmp.0.join("python/Lib/site-packages");
    let package = sp.join("faster_qwen3_tts");
    let module = sp.join("decorator.py");
    for dir in ["torch", "transformers", "numpy", "huggingface_hub", "kokoro", "faster_qwen3_tts"] {
        fs::create_dir_all(sp.join(dir)).unwrap();
    }
    write_file(&module, b"");
    assert_eq!(qwen3_package_paths(&cfg).into_iter().collect::<HashSet<_>>(), [package, module].into());
}

#[test]
fn voice_ids_allow_names_but_reject_unsafe_or_overlong_ids() {
    for id in ["af_heart", "My clone 2", "Zoë", &"é".repeat(150)] {
        assert!(valid_voice_id(id), "{id:?}");
    }
    for id in ["", "a/b", r"a\b", "a..b", "a'b", "a\nb", "a\0b", &"é".repeat(151)] {
        assert!(!valid_voice_id(id), "{id:?}");
    }
}

#[test]
fn server_errors_show_detail_validation_messages_or_fallback() {
    let status = reqwest::StatusCode::UNPROCESSABLE_ENTITY;
    for (body, expected) in [
        (r#"{"detail":"Choose a voice"}"#, "Choose a voice"),
        (r#"{"detail":[{"msg":"Missing text"},{},{"msg":"Invalid speed"}]}"#, "Missing text; Invalid speed"),
        ("  backend busy\n", "backend busy"),
        (" ", "The server answered with an error (HTTP 422)"),
    ] {
        assert_eq!(server_error(status, body), expected);
    }
}

#[test]
fn unreachable_messages_distinguish_connection_timeout_and_other_errors() {
    assert_eq!(server_unreachable_message(true, false, &"offline"),
               "VoiceLink's server is not running. Start it from the Dashboard first.");
    assert_eq!(server_unreachable_message(false, true, &"timeout"),
               "The server took too long to answer. The first Qwen3 request after starting can take a minute; try again.");
    let error = reqwest::Client::new().get("invalid URL").build().unwrap_err();
    let expected = format!("Could not reach VoiceLink's server: {error}");
    assert_eq!(server_unreachable(error), expected);
}

#[test]
fn path_size_sums_files_in_nested_dirs() {
    let tmp = TempDir::new();
    assert_eq!(path_size(&tmp.0.join("missing")), 0);
    assert_eq!(path_size(&tmp.0), 0);
    write_file(&tmp.0.join("top"), b"12");
    write_file(&tmp.0.join("nested/file"), b"345");
    assert_eq!(path_size(&tmp.0.join("top")), 2);
    assert_eq!(path_size(&tmp.0), 5);
}

#[test]
fn strips_log_colors() {
    let raw = "\u{1b}[32m22:26:01\u{1b}[0m | \u{1b}[1m    INFO\u{1b}[0m | Server ready";
    assert_eq!(strip_ansi(raw), "22:26:01 |     INFO | Server ready");
    assert_eq!(strip_ansi("plain line"), "plain line");
}
