//! Cursor 3.36+ agent-host 补丁：Magpie 网关协议、思考档位、/models 目录字段。
//!
//! 目标：`cursor-agent-host/dist/<chunk>.js` 与 `daemon.cjs`（按内容发现）。

use std::path::Path;

use crate::paths::Bundle;

/// `apiBackend` 默认 `responses`；对 Magpie `baseUrl` 强制走 Responses
const PROTOCOL_V2_SIGNATURE: &str =
    r##"e.apiBackend??"responses",i=function(e,t){return"chat_completions"===t?(0,ae.O0)(e,!0):(0,ae.O$)(e)}"##;
const PROTOCOL_V2_HOST_PROBE: &str = r##"baseUrl??"").includes(""##;

/// 3.36+ agent-host chunk：匿名 matcher + gpt-5 判定
const MODERN_CHUNK_EFFORT_OUTER: &str =
    "return function(e){const t=function(e){let t=e.trim().toLowerCase()";
const MODERN_CHUNK_EFFORT_END: &str = "}(e.id)}";
const GPT5_EFFORT_TEST: &str = r"if(/^gpt-5(?:\.\d+)?$/u.test(";

/// 3.36+ daemon：具名 effort 解析
const MODERN_DAEMON_RESOLVER: &str = "function resolveNativeEffortCapability(modelId)";
const MODERN_DAEMON_GPT5_BODY: &str =
    r"if(/^gpt-5(?:\.\d+)?$/u.test(normalized))return OPENAI_GPT5_EFFORT";
const EFFORT_GATE_DAEMON_PRISTINE: &str = "model.extendedCapabilitiesDetected===true?family.effort:void 0";
const EFFORT_GATE_DAEMON_PATCHED: &str = "family.effort";

/// 思考等级：档位常量 `const <spec>={param:"reasoning_effort",values:[...],defaultValue:"medium"}`
/// 前缀停在 `values:[` 之后，`values_start` 正好落在第一个值的引号上
const EFFORT_SPEC_PREFIX: &str = r##"{param:"reasoning_effort",values:["##;
/// 档位数组结束标记（`]` 及其后的固定字段）
const EFFORT_VALUES_SUFFIX: &str = r##"],defaultValue:"medium"}"##;
/// Magpie `/v1/models`：`reasoning_levels`、`native_endpoints`、`max_context_window`、`service_tiers`
const MAGPIE_CAT_CAP_PRISTINE: &str =
    "}(e.capabilities),T(e.context_length)?e.context_length:void 0),o=b(e.cost)";
const MAGPIE_CAT_CAP_PATCHED: &str = "}((()=>{const c=(0,r.u)(e.capabilities)?{...e.capabilities}:{};return Array.isArray(e.reasoning_levels)?{...c,reasoning_effort:e.reasoning_levels,supports_reasoning:!0!==c.supports_reasoning?!!e.reasoning:c.supports_reasoning}:c})()),T(e.context_length??e.context_window)?(e.context_length??e.context_window):void 0),o=b(e.cost)??(T(e.max_context_window)?Math.floor(e.max_context_window):void 0)";
const MAGPIE_CAT_API_PRISTINE: &str = "const t=k(e.api_types),";
const MAGPIE_CAT_API_PATCHED: &str = "const t=k(e.api_types)??(Array.isArray(e.native_endpoints)?e.native_endpoints.map((p)=>p.includes(\"responses\")?\"openai_responses\":p.includes(\"messages\")?\"anthropic_messages\":\"openai_chat\"):void 0),";
const MAGPIE_CAT_RETURN_PRISTINE: &str =
    "return{id:e.id,...void 0!==t?{api_types:t}:{},...void 0!==n?{capabilities:n}:{},...void 0!==o?{long_context_threshold_tokens:o}:{}";
const MAGPIE_CAT_RETURN_PATCHED: &str =
    "return{...Array.isArray(e.service_tiers)?{service_tiers:e.service_tiers}:{},id:e.id,...void 0!==t?{api_types:t}:{},...void 0!==n?{capabilities:n}:{},...(void 0!==o?{long_context_threshold_tokens:o}:T(e.max_context_window)?{long_context_threshold_tokens:Math.floor(e.max_context_window)}:{})";
const MAGPIE_CAT_PATCHED_MARKER: &str = "Array.isArray(e.reasoning_levels)";

/// 「必须声明 api_types 才给档位」的短路
const EFFORT_GATE_PRISTINE: &str = "return!0===e.extendedCapabilitiesDetected?t.effort:void 0";
const EFFORT_GATE_PATCHED: &str = "return t.effort";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProtocolState {
    Pristine,
    Patched,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EffortState {
    /// 原始：只认 gpt-5
    Pristine,
    /// 已打补丁，仅对指定前缀生效
    Prefix,
    /// 已打补丁，全模型生效（可能带排除列表）
    All,
    Unknown,
}

impl ProtocolState {
    pub fn label(self) -> &'static str {
        match self {
            Self::Pristine => "pristine",
            Self::Patched => "patched",
            Self::Unknown => "unknown",
        }
    }
}

impl EffortState {
    pub fn label(self) -> &'static str {
        match self {
            Self::Pristine => "pristine",
            Self::Prefix => "prefix",
            Self::All => "all",
            Self::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EffortScope {
    All,
    Prefix,
}

impl EffortScope {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "all" => Ok(Self::All),
            "prefix" => Ok(Self::Prefix),
            other => Err(format!("未知的 effort scope: {other}（可选 all / prefix）")),
        }
    }
}

#[derive(Debug, Clone)]
pub struct PatchOptions {
    pub host_pattern: String,
    pub scope: EffortScope,
    /// All 模式下排除的模型前缀（正则片段），留空表示不排除
    pub exclude: String,
    /// Prefix 模式下生效的模型前缀（正则片段）
    pub prefixes: String,
    pub values: Vec<String>,
    pub remove_gate: bool,
    pub node_check: bool,
}

impl Default for PatchOptions {
    fn default() -> Self {
        Self {
            host_pattern: "127.0.0.1".into(),
            scope: EffortScope::All,
            exclude: String::new(),
            prefixes: String::new(),
            values: vec![
                "none".into(),
                "low".into(),
                "medium".into(),
                "high".into(),
                "xhigh".into(),
                "max".into(),
            ],
            remove_gate: true,
            node_check: true,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CatalogState {
    Pristine,
    Patched,
    Unknown,
}

impl CatalogState {
    pub fn label(self) -> &'static str {
        match self {
            Self::Pristine => "pristine",
            Self::Patched => "patched",
            Self::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PatchKind {
    Protocol,
    Effort,
    Catalog,
}

impl PatchKind {
    pub fn parse(value: &str) -> Result<Vec<Self>, String> {
        match value {
            "protocol" => Ok(vec![Self::Protocol]),
            "effort" => Ok(vec![Self::Effort]),
            "catalog" => Ok(vec![Self::Catalog]),
            "all" => Ok(vec![Self::Protocol, Self::Effort, Self::Catalog]),
            other => Err(format!("未知的补丁类型: {other}（可选 protocol / effort / catalog / all）")),
        }
    }
}

#[derive(Debug)]
pub struct BundleStatus {
    pub tag: String,
    pub path: std::path::PathBuf,
    pub exists: bool,
    pub protocol: ProtocolState,
    pub effort: EffortState,
    pub catalog: CatalogState,
    pub sha256: Option<String>,
}

#[derive(Debug)]
pub struct BundleOutcome {
    pub tag: String,
    pub protocol: ProtocolState,
    pub effort: EffortState,
    pub catalog: CatalogState,
    pub changed: bool,
    pub notes: Vec<String>,
    pub error: Option<String>,
}

pub struct Patcher<'a> {
    options: &'a PatchOptions,
    backup_dir: &'a Path,
}

impl<'a> Patcher<'a> {
    pub fn new(options: &'a PatchOptions, backup_dir: &'a Path) -> Self {
        Self { options, backup_dir }
    }

    pub fn status(&self, bundle: &Bundle) -> BundleStatus {
        if !bundle.exists() {
            return BundleStatus {
                tag: bundle.tag.clone(),
                path: bundle.path.clone(),
                exists: false,
                protocol: ProtocolState::Unknown,
                effort: EffortState::Unknown,
                catalog: CatalogState::Unknown,
                sha256: None,
            };
        }

        let text = match read_bundle_text(&bundle.path) {
            Ok(text) => text,
            Err(_) => {
                return BundleStatus {
                    tag: bundle.tag.clone(),
                    path: bundle.path.clone(),
                    exists: true,
                    protocol: ProtocolState::Unknown,
                    effort: EffortState::Unknown,
                    catalog: CatalogState::Unknown,
                    sha256: None,
                };
            }
        };

        BundleStatus {
            tag: bundle.tag.clone(),
            path: bundle.path.clone(),
            exists: true,
            protocol: detect_protocol(&text),
            effort: detect_effort(&text),
            catalog: detect_catalog(&text),
            sha256: None,
        }
    }

    pub fn apply(&self, bundle: &Bundle, kinds: &[PatchKind]) -> BundleOutcome {
        let mut outcome = BundleOutcome {
            tag: bundle.tag.clone(),
            protocol: ProtocolState::Unknown,
            effort: EffortState::Unknown,
            catalog: CatalogState::Unknown,
            changed: false,
            notes: Vec::new(),
            error: None,
        };

        if !bundle.exists() {
            outcome.error = Some(format!("文件不存在: {}", bundle.path.display()));
            return outcome;
        }

        let original = match read_bundle_text(&bundle.path) {
            Ok(text) => text,
            Err(err) => {
                outcome.error = Some(format!("读取失败: {err}"));
                return outcome;
            }
        };

        let mut text = original.clone();

        if kinds.contains(&PatchKind::Protocol) {
            match apply_protocol(&text, &self.options.host_pattern) {
                ProtocolOutcome::Already => {
                    outcome.protocol = ProtocolState::Patched;
                    outcome.notes.push("protocol 已打过".into());
                }
                ProtocolOutcome::NoChange(state) => {
                    outcome.protocol = state;
                }
                ProtocolOutcome::Changed { text: next, note } => {
                    text = next;
                    outcome.protocol = ProtocolState::Patched;
                    outcome.notes.push(note);
                }
                ProtocolOutcome::AnchorMissing => {
                    outcome.protocol = ProtocolState::Unknown;
                    outcome.notes.push("protocol 无锚点，跳过".into());
                }
            }
        } else {
            outcome.protocol = detect_protocol(&text);
        }

        if kinds.contains(&PatchKind::Effort) {
            match apply_effort(&text, self.options) {
                EffortOutcome::Already(state) => {
                    outcome.effort = state;
                    outcome.notes.push(format!("effort 已是 {} 形态", state.label()));
                }
                EffortOutcome::Changed { text: next, state, notes } => {
                    text = next;
                    outcome.effort = state;
                    outcome.notes.extend(notes);
                }
                EffortOutcome::AnchorMissing => {
                    outcome.effort = EffortState::Unknown;
                    outcome.notes.push("effort 无锚点，跳过".into());
                }
            }
        } else {
            outcome.effort = detect_effort(&text);
        }

        if kinds.contains(&PatchKind::Catalog) {
            match apply_catalog(&text) {
                CatalogOutcome::Already => {
                    outcome.catalog = CatalogState::Patched;
                    outcome.notes.push("catalog 已打过 (magpie)".into());
                }
                CatalogOutcome::Changed { text: next, note } => {
                    text = next;
                    outcome.catalog = CatalogState::Patched;
                    outcome.notes.push(note);
                }
                CatalogOutcome::AnchorMissing => {
                    outcome.catalog = CatalogState::Unknown;
                    outcome.notes.push("catalog 无锚点，跳过".into());
                }
            }
        } else {
            outcome.catalog = detect_catalog(&text);
        }

        if text == original {
            return outcome;
        }

        if let Err(err) = self.backup(bundle, &original) {
            outcome.error = Some(format!("备份失败: {err}"));
            return outcome;
        }

        if let Err(err) = std::fs::write(&bundle.path, text.as_bytes()) {
            outcome.error = Some(format!("写入失败: {err}"));
            return outcome;
        }

        if self.options.node_check {
            if let Some(err) = run_node_check(&bundle.path) {
                // 保留失败产物便于排查，同时还原正式文件
                let failed_copy = self
                    .backup_dir
                    .join(format!("main.js.{}.failed.js", bundle.tag));
                let _ = std::fs::write(&failed_copy, text.as_bytes());
                let _ = std::fs::write(&bundle.path, original.as_bytes());
                outcome.error = Some(format!(
                    "node --check 未通过，已还原: {err}（失败产物: {}）",
                    failed_copy.display()
                ));
                return outcome;
            }
            outcome.notes.push("node --check 通过".into());
        }

        outcome.changed = true;
        outcome
    }

    fn backup(&self, bundle: &Bundle, original: &str) -> Result<(), String> {
        std::fs::create_dir_all(self.backup_dir).map_err(|e| e.to_string())?;
        let name = format!("main.js.{}.{}.bak", bundle.tag, timestamp());
        std::fs::write(self.backup_dir.join(name), original.as_bytes()).map_err(|e| e.to_string())
    }

    /// 找到最早的备份并还原（备份文件名带时间戳，可以稳定排序）
    pub fn restore_origin(&self, bundle: &Bundle) -> Result<Option<String>, String> {
        let prefix = format!("main.js.{}.", bundle.tag);
        let entries = match std::fs::read_dir(self.backup_dir) {
            Ok(entries) => entries,
            Err(_) => return Ok(None),
        };

        let mut candidates: Vec<_> = entries
            .flatten()
            .filter(|entry| {
                let name = entry.file_name().to_string_lossy().to_string();
                name.starts_with(&prefix) && name.ends_with(".bak")
            })
            .collect();
        candidates.sort_by_key(|entry| entry.file_name());

        let Some(entry) = candidates.first() else {
            return Ok(None);
        };

        let content = std::fs::read(entry.path()).map_err(|e| e.to_string())?;
        std::fs::write(&bundle.path, content).map_err(|e| e.to_string())?;
        Ok(Some(entry.file_name().to_string_lossy().to_string()))
    }
}

enum ProtocolOutcome {
    Already,
    NoChange(ProtocolState),
    Changed { text: String, note: String },
    AnchorMissing,
}

fn apply_protocol(text: &str, host: &str) -> ProtocolOutcome {
    apply_protocol_v2(text, host)
}

fn apply_protocol_v2(text: &str, host: &str) -> ProtocolOutcome {
    match detect_protocol_v2(text) {
        ProtocolState::Unknown => return ProtocolOutcome::AnchorMissing,
        ProtocolState::Patched => {
            return match retarget_host_v2(text, host) {
                Some(next) => ProtocolOutcome::Changed { text: next, note: "protocol 已更新 host (v2)".into() },
                None => ProtocolOutcome::Already,
            };
        }
        ProtocolState::Pristine => {}
    }

    let mut out = text.to_string();
    let mut changed = false;
    let replacements = protocol_v2_replacements(host);
    for (from, to) in replacements {
        if out.contains(&from) {
            out = out.replace(&from, &to);
            changed = true;
        }
    }
    if !changed {
        return ProtocolOutcome::AnchorMissing;
    }
    ProtocolOutcome::Changed { text: out, note: "protocol 已修补 (v2)".into() }
}

fn protocol_v2_replacements(host: &str) -> Vec<(String, String)> {
    vec![
        (
            r#"r=e.apiBackend??"responses""#.into(),
            format!(r#"r=(e.baseUrl??"").includes("{host}")?"responses":e.apiBackend??"responses""#),
        ),
        (
            r#"o=t.apiBackend??"responses""#.into(),
            format!(r#"o=(t.baseUrl??"").includes("{host}")?"responses":t.apiBackend??"responses""#),
        ),
        (
            r#"apiBackend:r.model.endpoint.apiBackend??"responses""#.into(),
            format!(
                r#"apiBackend:(r.model.endpoint.baseUrl??"").includes("{host}")?"responses":r.model.endpoint.apiBackend??"responses""#
            ),
        ),
        (
            r#"sn(e.apiBackend??"responses")"#.into(),
            format!(r#"sn((e.baseUrl??"").includes("{host}")?"responses":e.apiBackend??"responses")"#),
        ),
    ]
}

fn retarget_host_v2(text: &str, host: &str) -> Option<String> {
    let anchor_at = text.find(PROTOCOL_V2_HOST_PROBE)?;
    let value_start = anchor_at + PROTOCOL_V2_HOST_PROBE.len();
    let value_end = value_start + text[value_start..].find('"')?;
    let current = &text[value_start..value_end];
    if current == host {
        return None;
    }
    let from = format!(r#"baseUrl??"").includes("{current}")"#);
    let to = format!(r#"baseUrl??"").includes("{host}")"#);
    Some(text.replace(&from, &to))
}

enum CatalogOutcome {
    Already,
    Changed { text: String, note: String },
    AnchorMissing,
}

fn detect_catalog(text: &str) -> CatalogState {
    if text.contains(MAGPIE_CAT_PATCHED_MARKER) && text.contains("e.native_endpoints") {
        CatalogState::Patched
    } else if text.contains(MAGPIE_CAT_CAP_PRISTINE) && text.contains(MAGPIE_CAT_API_PRISTINE) {
        CatalogState::Pristine
    } else {
        CatalogState::Unknown
    }
}

fn apply_catalog(text: &str) -> CatalogOutcome {
    match detect_catalog(text) {
        CatalogState::Patched => return CatalogOutcome::Already,
        CatalogState::Unknown => return CatalogOutcome::AnchorMissing,
        CatalogState::Pristine => {}
    }

    let mut out = text.to_string();
    let replacements = [
        (MAGPIE_CAT_CAP_PRISTINE, MAGPIE_CAT_CAP_PATCHED),
        (MAGPIE_CAT_API_PRISTINE, MAGPIE_CAT_API_PATCHED),
        (MAGPIE_CAT_RETURN_PRISTINE, MAGPIE_CAT_RETURN_PATCHED),
    ];
    let mut changed = false;
    for (from, to) in replacements {
        if out.contains(from) {
            out = out.replacen(from, to, 1);
            changed = true;
        }
    }

    if changed {
        CatalogOutcome::Changed {
            text: out,
            note: "catalog 已修补 (Magpie reasoning_levels / context / service_tiers)".into(),
        }
    } else {
        CatalogOutcome::AnchorMissing
    }
}

enum EffortOutcome {
    Already(EffortState),
    Changed { text: String, state: EffortState, notes: Vec<String> },
    AnchorMissing,
}

fn apply_effort(text: &str, options: &PatchOptions) -> EffortOutcome {
    match effort_flavor(text) {
        Some(EffortFlavor::ModernChunk) => apply_effort_modern_chunk(text, options),
        Some(EffortFlavor::ModernDaemon) => apply_effort_modern_daemon(text, options),
        None => EffortOutcome::AnchorMissing,
    }
}

/// host chunk 上 prefix 形态的匹配函数体
fn build_body(test_var: &str, spec: &str, options: &PatchOptions) -> String {
    let test_var = if test_var.is_empty() { "t" } else { test_var };
    match options.scope {
        EffortScope::All => {
            if options.exclude.trim().is_empty() {
                format!("return {spec}")
            } else {
                format!("if(!/^(?:{})/u.test({test_var}))return {spec}", options.exclude)
            }
        }
        EffortScope::Prefix => format!(
            r#"if(/^gpt-5(?:\.\d+)?$/u.test({test_var})||/^(?:{})/u.test({test_var}))return {spec}"#,
            options.prefixes
        ),
    }
}

/// 找到档位数组，返回 (起始, 结束, 替换内容)；已相同则 `None`
///
/// 注意：bundle 里可能有多个同名短变量（`const w=` 也用于无关工具函数），
/// 所以必须用 `{param:"reasoning_effort"` 这个特征串定位，而不是盲找 `const w=`。
fn rewrite_values(text: &str, spec: &str, values: &[String]) -> Option<(usize, usize, String)> {
    let expect = format!("const {spec}=");
    let mut search_from = 0;

    // 逐个候选核对：特征串紧跟在 `const <spec>=` 之后才算命中
    let spec_prefix_at = loop {
        let found = search_from + text[search_from..].find(EFFORT_SPEC_PREFIX)?;
        if found >= expect.len() && &text[found - expect.len()..found] == expect.as_str() {
            break found;
        }
        search_from = found + 1;
    };

    let values_start = spec_prefix_at + EFFORT_SPEC_PREFIX.len();
    let values_end = values_start + text[values_start..].find(EFFORT_VALUES_SUFFIX)?;

    let quoted: Vec<String> = values.iter().map(|v| format!("\"{v}\"")).collect();
    let replacement = quoted.join(",");

    if &text[values_start..values_end] == replacement {
        return None;
    }

    Some((values_start, values_end, replacement))
}
fn detect_protocol_v2(text: &str) -> ProtocolState {
    if text.contains(PROTOCOL_V2_HOST_PROBE) {
        ProtocolState::Patched
    } else if text.contains(PROTOCOL_V2_SIGNATURE) || text.contains(r#"apiBackend??"responses""#) {
        ProtocolState::Pristine
    } else {
        ProtocolState::Unknown
    }
}

pub fn detect_protocol(text: &str) -> ProtocolState {
    detect_protocol_v2(text)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum EffortFlavor {
    ModernChunk,
    ModernDaemon,
}

fn effort_flavor(text: &str) -> Option<EffortFlavor> {
    if text.contains(MODERN_DAEMON_RESOLVER)
        && (text.contains(MODERN_DAEMON_GPT5_BODY) || text.contains("return OPENAI_GPT5_EFFORT"))
    {
        return Some(EffortFlavor::ModernDaemon);
    }
    if text.contains(MODERN_CHUNK_EFFORT_OUTER) && text.contains(GPT5_EFFORT_TEST) {
        return Some(EffortFlavor::ModernChunk);
    }
    if let Some(spec) = reasoning_effort_spec_name(text) {
        if text.contains(MODERN_CHUNK_EFFORT_OUTER) && text.contains(MODERN_CHUNK_EFFORT_END) {
            return Some(EffortFlavor::ModernChunk);
        }
        if text.contains(&format!("return {spec}")) && !text.contains(GPT5_EFFORT_TEST) {
            return Some(EffortFlavor::ModernChunk);
        }
    }
    None
}

pub fn detect_effort(text: &str) -> EffortState {
    match effort_flavor(text) {
        Some(EffortFlavor::ModernChunk) => detect_effort_modern_chunk(text),
        Some(EffortFlavor::ModernDaemon) => detect_effort_modern_daemon(text),
        None => EffortState::Unknown,
    }
}

fn detect_effort_modern_chunk(text: &str) -> EffortState {
    if let Some((_spec, (outer_start, outer_end))) = modern_chunk_effort_span(text) {
        let fragment = &text[outer_start..outer_end];
        if fragment.contains("||/^(?:") {
            return EffortState::Prefix;
        }
        if fragment.contains(GPT5_EFFORT_TEST) {
            return EffortState::Pristine;
        }
        if fragment.starts_with("return ") && !fragment.starts_with("return function") {
            return EffortState::All;
        }
    }
    if let Some(spec) = reasoning_effort_spec_name(text) {
        if text.contains(&format!("return {spec}")) && !text.contains(GPT5_EFFORT_TEST) {
            return EffortState::All;
        }
    }
    EffortState::Unknown
}

fn reasoning_effort_spec_name(text: &str) -> Option<String> {
    let spec_prefix_at = text.find(EFFORT_SPEC_PREFIX)?;
    let const_at = text[..spec_prefix_at].rfind("const ")?;
    let spec_start = const_at + "const ".len();
    let spec_end = spec_start + text[spec_start..].find('=')?;
    let spec = text[spec_start..spec_end].trim();
    if spec.is_empty() {
        None
    } else {
        Some(spec.to_string())
    }
}

fn detect_effort_modern_daemon(text: &str) -> EffortState {
    if text.contains(&format!("return {EFFORT_GATE_DAEMON_PATCHED}")) {
        return EffortState::All;
    }
    if text.contains(MODERN_DAEMON_GPT5_BODY) {
        return EffortState::Pristine;
    }
    if text.contains("return OPENAI_GPT5_EFFORT") && !text.contains(MODERN_DAEMON_GPT5_BODY) {
        return EffortState::All;
    }
    EffortState::Unknown
}

fn apply_effort_modern_chunk(text: &str, options: &PatchOptions) -> EffortOutcome {
    let Some(spec) = reasoning_effort_spec_name(text) else {
        return EffortOutcome::AnchorMissing;
    };

    let desired_state = match options.scope {
        EffortScope::All => EffortState::All,
        EffortScope::Prefix => EffortState::Prefix,
    };

    let current = detect_effort_modern_chunk(text);
    let span = modern_chunk_effort_span(text);
    if span.is_none() && current == EffortState::Unknown {
        return EffortOutcome::AnchorMissing;
    }
    if current == desired_state && !values_need_rewrite(text, &spec, &options.values) && !needs_gate_patch(text, options) {
        return EffortOutcome::Already(desired_state);
    }

    let mut edits: Vec<(usize, usize, String)> = Vec::new();
    let mut notes: Vec<String> = Vec::new();

    if let Some((_, (outer_start, outer_end))) = span {
        match options.scope {
            EffortScope::All => {
                // outer_end 包含外层函数末尾的 `}`，替换时必须补回，否则语法断裂
                edits.push((outer_start, outer_end, format!("return {spec}}}")));
                notes.push("匹配函数改为 all 形态 (host chunk)".into());
            }
            EffortScope::Prefix => {
                let old = format!(r"if(/^gpt-5(?:\.\d+)?$/u.test(t))return {spec}");
                let Some(rel) = text[outer_start..outer_end].find(&old) else {
                    return EffortOutcome::AnchorMissing;
                };
                let at = outer_start + rel;
                edits.push((at, at + old.len(), build_body("t", &spec, options)));
                notes.push("匹配函数改为 prefix 形态 (host chunk)".into());
            }
        }
    } else if options.scope == EffortScope::Prefix && current != EffortState::Prefix {
        // 已打过 all 形态，原始 matcher 锚点已消失，无法再切回 prefix
        return EffortOutcome::AnchorMissing;
    }

    if let Some((start, end, replacement)) = rewrite_values_for_spec(text, &spec, &options.values) {
        edits.push((start, end, replacement));
        notes.push(format!("档位改为 [{}]", options.values.join(",")));
    }

    if options.remove_gate {
        if let Some(at) = text.find(EFFORT_GATE_PRISTINE) {
            edits.push((at, at + EFFORT_GATE_PRISTINE.len(), EFFORT_GATE_PATCHED.to_string()));
            notes.push("移除 api_types 前置条件".into());
        }
    }

    apply_edits(text, edits, desired_state, notes)
}

fn modern_chunk_effort_span(text: &str) -> Option<(String, (usize, usize))> {
    let spec = reasoning_effort_spec_name(text)?;
    let outer_start = text.find(MODERN_CHUNK_EFFORT_OUTER)?;
    let outer_end = outer_start + text[outer_start..].find(MODERN_CHUNK_EFFORT_END)? + MODERN_CHUNK_EFFORT_END.len();
    Some((spec, (outer_start, outer_end)))
}

fn apply_effort_modern_daemon(text: &str, options: &PatchOptions) -> EffortOutcome {
    let desired_state = match options.scope {
        EffortScope::All => EffortState::All,
        EffortScope::Prefix => EffortState::Prefix,
    };

    let mut edits: Vec<(usize, usize, String)> = Vec::new();
    let mut notes: Vec<String> = Vec::new();

    let current = detect_effort_modern_daemon(text);

    if options.scope == EffortScope::All {
        if let Some(at) = text.find(MODERN_DAEMON_GPT5_BODY) {
            if current != EffortState::All {
                edits.push((at, at + MODERN_DAEMON_GPT5_BODY.len(), "return OPENAI_GPT5_EFFORT".into()));
                notes.push("matcher 改为全模型 (daemon)".into());
            }
        } else if current != EffortState::All {
            return EffortOutcome::AnchorMissing;
        }
    } else if let Some(at) = text.find(MODERN_DAEMON_GPT5_BODY) {
        let replacement = format!(
            r"if(/^gpt-5(?:\.\d+)?$/u.test(normalized)||/^(?:{})/u.test(normalized))return OPENAI_GPT5_EFFORT",
            options.prefixes
        );
        edits.push((at, at + MODERN_DAEMON_GPT5_BODY.len(), replacement));
        notes.push("matcher 改为 prefix (daemon)".into());
    }

    if let Some((start, end, replacement)) = rewrite_values_for_spec(text, "OPENAI_GPT5_EFFORT", &options.values) {
        edits.push((start, end, replacement));
        notes.push(format!("档位改为 [{}]", options.values.join(",")));
    }

    if options.remove_gate {
        if let Some(at) = text.find(EFFORT_GATE_DAEMON_PRISTINE) {
            edits.push((at, at + EFFORT_GATE_DAEMON_PRISTINE.len(), EFFORT_GATE_DAEMON_PATCHED.to_string()));
            notes.push("移除 api_types 前置条件 (daemon)".into());
        }
    }

    if edits.is_empty() {
        return EffortOutcome::Already(current);
    }

    apply_edits(text, edits, desired_state, notes)
}

fn needs_gate_patch(text: &str, options: &PatchOptions) -> bool {
    options.remove_gate && text.contains(EFFORT_GATE_PRISTINE)
}

fn values_need_rewrite(text: &str, spec: &str, values: &[String]) -> bool {
    rewrite_values_for_spec(text, spec, values).is_some()
}

fn rewrite_values_for_spec(text: &str, spec: &str, values: &[String]) -> Option<(usize, usize, String)> {
    if let Some(hit) = rewrite_values(text, spec, values) {
        return Some(hit);
    }
    let assign = format!("{spec}=");
    let spec_prefix_at = text.find(&assign)?;
    let tail = &text[spec_prefix_at + assign.len()..];
    let values_rel = tail.find("values:[")?;
    if values_rel > 200 || !tail[..values_rel].contains("reasoning_") {
        return None;
    }
    let values_start = spec_prefix_at + assign.len() + values_rel + "values:[".len();
    let values_end = values_start + text[values_start..].find(']')?;
    let quoted: Vec<String> = values.iter().map(|v| format!("\"{v}\"")).collect();
    let replacement = quoted.join(",");
    if &text[values_start..values_end] == replacement {
        return None;
    }
    Some((values_start, values_end, replacement))
}

fn apply_edits(text: &str, mut edits: Vec<(usize, usize, String)>, state: EffortState, notes: Vec<String>) -> EffortOutcome {
    if edits.is_empty() {
        return EffortOutcome::Already(state);
    }
    edits.sort_by_key(|(start, _, _)| *start);
    let mut out = text.to_string();
    for (start, end, replacement) in edits.into_iter().rev() {
        out.replace_range(start..end, &replacement);
    }
    EffortOutcome::Changed { text: out, state, notes }
}

fn run_node_check(path: &Path) -> Option<String> {
    let output = std::process::Command::new("node")
        .arg("--check")
        .arg(path)
        .output()
        .ok()?;

    if output.status.success() {
        return None;
    }
    let stderr = String::from_utf8_lossy(&output.stderr);
    let detail: Vec<&str> = stderr
        .lines()
        .filter(|line| !line.trim().is_empty())
        .take(3)
        .collect();
    Some(detail.join(" | "))
}

fn timestamp() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    format!("{secs}")
}

/// 一次性读入整个 bundle。
///
/// 先按文件长度预留缓冲，避免默认实现那种分段扩容 + 反复重新分配；
/// 这两个 bundle 分别是 10 MB 和 5 MB，预留能省掉一轮拷贝。
pub fn discover_bundles(app_dir: &Path) -> Vec<Bundle> {
    use std::path::PathBuf;

    let extensions = app_dir.join("resources").join("app").join("extensions");
    let mut paths: Vec<PathBuf> = Vec::new();

    let host_dist = extensions.join("cursor-agent-host").join("dist");
    if host_dist.is_dir() {
        let daemon = host_dist
            .join("agent-host-daemon")
            .join("dist")
            .join("bin")
            .join("daemon.cjs");
        if daemon.is_file() {
            paths.push(daemon);
        }
        if let Ok(entries) = std::fs::read_dir(&host_dist) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.extension().is_some_and(|ext| ext == "js")
                    && path
                        .file_stem()
                        .and_then(|name| name.to_str())
                        .is_some_and(|stem| !stem.is_empty() && stem.chars().all(|ch| ch.is_ascii_digit()))
                {
                    paths.push(path);
                }
            }
        }
    }

    paths.sort();
    paths.dedup();

    let mut bundles = Vec::new();
    for path in paths {
        let Ok(text) = read_bundle_text(&path) else { continue };
        if detect_protocol_v2(&text) != ProtocolState::Unknown
            || effort_flavor(&text).is_some()
            || detect_catalog(&text) != CatalogState::Unknown
        {
            bundles.push(Bundle {
                tag: bundle_tag(&path),
                path,
            });
        }
    }
    bundles
}

fn bundle_tag(path: &Path) -> String {
    if path.file_name().is_some_and(|name| name == "daemon.cjs") {
        return "daemon".into();
    }
    if path.file_name().is_some_and(|name| name == "main.js") {
        if let Some(ext_name) = path
            .parent()
            .and_then(|dist| dist.parent())
            .and_then(|ext| ext.file_name())
        {
            return ext_name.to_string_lossy().into_owned();
        }
    }
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_else(|| path.to_string_lossy().into_owned())
}

fn read_bundle_text(path: &Path) -> std::io::Result<String> {
    use std::io::Read;

    let mut file = std::fs::File::open(path)?;
    let size = file.metadata().map(|meta| meta.len()).unwrap_or(0) as usize;
    let mut bytes = Vec::with_capacity(size + 1);
    file.read_to_end(&mut bytes)?;

    // bundle 是 UTF-8 无 BOM；损坏时退回宽松解码而不是丢弃内容
    match String::from_utf8(bytes) {
        Ok(text) => Ok(text),
        Err(err) => Ok(String::from_utf8_lossy(err.as_bytes()).into_owned()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn modern_effort_snippet(matcher_body: &str) -> String {
        format!(
            r##"const f={{param:"reasoning_effort",values:["low","medium","high","xhigh"],defaultValue:"medium"}};return function(e){{const t=function(e){{let t=e.trim().toLowerCase();return t}}(e);{matcher_body}}}(e.id)}}"##
        )
    }

    #[test]
    fn unknown_without_anchor() {
        assert_eq!(detect_effort("nothing"), EffortState::Unknown);
        assert_eq!(detect_protocol("nothing"), ProtocolState::Unknown);
        assert_eq!(detect_catalog("nothing"), CatalogState::Unknown);
        assert!(matches!(apply_effort("nothing", &PatchOptions::default()), EffortOutcome::AnchorMissing));
    }

    #[test]
    fn protocol_v2_retarget() {
        let patched = r#"r=(e.baseUrl??"").includes("old.host")?"responses":e.apiBackend??"responses""#;
        assert_eq!(detect_protocol(patched), ProtocolState::Patched);
        let ProtocolOutcome::Changed { text, .. } = apply_protocol(patched, "127.0.0.1") else {
            panic!("expected retarget");
        };
        assert!(text.contains("127.0.0.1"));
        assert!(!text.contains("old.host"));
    }

  #[test]
    fn patches_modern_host_snippet() {
        const PROTO: &str = concat!(
            r##"contextLength,r=e.apiBackend??"responses",i=function(e,t){return"chat_completions"===t?(0,ae.O0)(e,!0):(0,ae.O$)(e)}"##,
            r##"(function(){return 1})()"##
        );
        assert_eq!(detect_protocol(PROTO), ProtocolState::Pristine);
        let ProtocolOutcome::Changed { text, .. } = apply_protocol(PROTO, "api.example.com") else {
            panic!("v2 apply");
        };
        assert!(text.contains(r#"(e.baseUrl??"").includes("api.example.com")"#));
        assert_eq!(detect_protocol(&text), ProtocolState::Patched);

        const EFFORT: &str = concat!(
            r##"function k(e){const f={param:"reasoning_effort",values:["low","medium","high","xhigh"],defaultValue:"medium"};"##,
            r##"return function(e){const t=function(e){let t=e.trim().toLowerCase();const n=t.lastIndexOf("/");-1!==n&&(t=t.slice(n+1));const o=t.indexOf("@");return-1!==o&&(t=t.slice(0,o)),t}(e);if(/^gpt-5(?:\.\d+)?$/u.test(t))return f}(e.id)}"##
        );
        assert_eq!(detect_effort(EFFORT), EffortState::Pristine);
        let EffortOutcome::Changed { text: next, state, .. } =
            apply_effort(EFFORT, &PatchOptions::default())
        else {
            panic!("modern chunk effort");
        };
        assert_eq!(state, EffortState::All);
        assert_eq!(detect_effort(&next), EffortState::All);
        assert!(next.ends_with("return f}"));
        assert!(!next.contains("gpt-5"));
    }

    #[test]
    fn rewrites_daemon_values_with_line_continuation() {
        let text = "OPENAI_GPT5_EFFORT={param:\"reasoning_e\\\nffort\",values:[\"low\",\"medium\",\"high\",\"xhigh\"],defaultValue:\"medium\"}";
        let values = vec!["none".to_string(), "max".to_string()];
        let (start, end, replacement) =
            rewrite_values_for_spec(text, "OPENAI_GPT5_EFFORT", &values).expect("rewrite");
        let mut out = text.to_string();
        out.replace_range(start..end, &replacement);
        assert!(out.contains("values:[\"none\",\"max\"]"));
        assert!(out.contains("reasoning_e\\\nffort"));
    }

    #[test]
    fn modern_effort_all_and_values() {
        let text = modern_effort_snippet(r"if(/^gpt-5(?:\.\d+)?$/u.test(t))return f");
        assert_eq!(detect_effort(&text), EffortState::Pristine);
        let mut options = PatchOptions::default();
        options.values = vec!["none".into(), "high".into(), "max".into()];
        let EffortOutcome::Changed { text: next, state, .. } = apply_effort(&text, &options) else {
            panic!("expected change");
        };
        assert_eq!(state, EffortState::All);
        assert!(next.contains(r#"values:["none","high","max"],defaultValue:"medium""#));
    }

    #[test]
    fn patches_magpie_catalog_snippet() {
        let sample = format!("{api}foo{cap}bar;{ret},foo:1}}", api = MAGPIE_CAT_API_PRISTINE, cap = MAGPIE_CAT_CAP_PRISTINE, ret = MAGPIE_CAT_RETURN_PRISTINE);
        assert_eq!(detect_catalog(&sample), CatalogState::Pristine);
        let CatalogOutcome::Changed { text, .. } = apply_catalog(&sample) else {
            panic!("catalog apply");
        };
        assert_eq!(detect_catalog(&text), CatalogState::Patched);
        assert!(text.contains("reasoning_levels"));
        assert!(text.contains("service_tiers"));
        assert!(matches!(apply_catalog(&text), CatalogOutcome::Already));
    }
}
