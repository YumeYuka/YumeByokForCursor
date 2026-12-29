#!/usr/bin/env python3
"""Cursor Private Inference local-mode patch (Windows x64, Cursor 3.36.16).

This consolidates every local fix needed to run the "Cursor Private Inference"
build against a local OpenAI-compatible gateway (Magpie by default):

  * enables the buildFlags localMode flag in every checked bundle;
  * opens the local team/private-inference gates in the extension host, workbench,
    agent-host and daemon;
  * replaces the server PrivateInferenceService/AdmitRun usage-admission call
    with a local admission + Cursor's own prompt-model metadata builder;
  * writes C:\\ProgramData\\Cursor\\private-inference.toml with a dynamic
    show_listed_models provider pointing at the active YBC provider (Magpie);
  * updates product.json checksums and backs up every changed file.

Run elevated (Program Files is protected):
    python cursor_local_mode_patch.py
    python cursor_local_mode_patch.py --status
    python cursor_local_mode_patch.py --restore

YBC protocol/effort/catalog patches are still provided by ybc.exe:
    ybc apply   (or: ybc set --base-url ... --api-key ...)
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_APP = Path(r"C:\Program Files\cursor\resources\app")
CONFIG_DIR = Path(os.environ.get("YBC_CONFIG_DIR") or (Path.home() / ".config" / "ybc"))
PROVIDERS = CONFIG_DIR / "providers.yaml"
KEY_FILE = CONFIG_DIR / "private-inference.key"
PI_CONFIG = Path(os.environ.get("YBC_PI_CONFIG") or r"C:\ProgramData\Cursor\private-inference.toml")
BACKUP_ROOT = CONFIG_DIR / "js-backups"

DAEMON_REL = "extensions/cursor-agent-host/dist/agent-host-daemon/dist/bin/daemon.cjs"
DAEMON_ANCHOR = "async function readDaemonTeamMembership(input2){let accessToken;"
DAEMON_PATCHED = 'async function readDaemonTeamMembership(input2){return"enabled";let accessToken;'

LOCALMODE_RE = re.compile(rb"cursorPredictionOptions:!1,localMode:(!1|!0),")
LOCALMODE_TRUE = b"cursorPredictionOptions:!1,localMode:!0,"

# (relative path, pristine, patched)
REPLACEMENTS: list[tuple[str, str, str]] = [
    (
        "extensions/cursor-agent-host/dist/main.js",
        'function es(){return"team-setting"===Xn().kind?o.cursor.getPrivateInferenceEnablement():"enabled"}',
        'function es(){return"enabled"}',
    ),
    (
        "extensions/cursor-agent-host/dist/3905.js",
        'if("enabled"!==r)throw new Error(`Private inference is ${r} for this team`);',
        "",
    ),
    (
        "out/vs/workbench/api/node/extensionHostProcess.js",
        'getPrivateInferenceEnablement(){return this._initData.environment.privateInferenceEnabled?"enabled":"disabled"}',
        'getPrivateInferenceEnablement(){return"enabled"}',
    ),
    (
        "out/vs/workbench/api/worker/extensionHostWorkerMain.js",
        'getPrivateInferenceEnablement(){return this._initData.environment.privateInferenceEnabled?"enabled":"disabled"}',
        'getPrivateInferenceEnablement(){return"enabled"}',
    ),
    (
        "out/vs/workbench/workbench.glass.main.js",
        'function kod(t){return t===!0?"enabled":"disabled"}',
        'function kod(t){return"enabled"}',
    ),
    (
        "out/vs/workbench/workbench.desktop.main.js",
        'function e8a(e){return e===!0?"enabled":"disabled"}',
        'function e8a(e){return"enabled"}',
    ),
    (
        DAEMON_REL,
        'function teamEnablementForTurn(membership){switch(membership){case"pending":return"unavailable";case"switchable":return"disabled";default:return membership}}',
        'function teamEnablementForTurn(membership){return"enabled"}',
    ),
    (
        DAEMON_REL,
        'function teamEnablementAtActivation(membership,configFilePresent){return membership==="pending"&&!configFilePresent?"unavailable":membership==="switchable"?"pending":membership}',
        'function teamEnablementAtActivation(membership,configFilePresent){return"enabled"}',
    ),
]

ADMISSION_NAME = "94698(e,t,n){"
ADMISSION_NEXT = ",14039(e,t,n)"
ADMISSION_FINAL = (
    "94698(e,t,n){n.d(t,{$:()=>c});var o=n(23516),r=n(8844),i=n(45904),s=n(63765),a=n(1025),d=n(26814),p=n(15658);"
    "function c(e,t,n=()=>new Date){const l=new p.Fs({});return async c=>{c.signal.throwIfAborted();"
    "/*private-inference-usage-admission-local-bypass*/"
    "const u=l.metadata.promptModelMetadata({modelName:c.modelId,promptModel:void 0===c.promptModel?void 0:"
    "{modelId:c.promptModel.modelId,parameters:c.promptModel.parameters}});"
    "return{onUsage:()=>{},finish:()=>{},resolvedModelMetadata:(0,d.Wt)(u,void 0===c.promptModel?c.modelId:c.promptModel.modelId),nonFileRules:[]}}}}"
)
ADMISSION_MARKER = "private-inference-usage-admission-local-bypass"

# Private-inference model picker / request-path additions (Cursor 3.36.16).
PI_MARKERS = {
    "expanded reasoning levels": "/*pi-expanded-reasoning-levels*/",
    "service tier model row": "/*pi-service-tiers-row*/",
    "service tier normalized": "/*pi-service-tiers-normalized*/",
    "service tier auth merge": "/*pi-service-tiers-merge*/",
    "context window expansion": "/*pi-context-window-expansion*/",
    "context presets": "/*pi-context-presets*/",
    "context presets picker": "/*pi-context-presets-picker*/",
    "context presets validation": "/*pi-context-presets-validation*/",
    "service tier probe": "/*pi-service-tiers-probe*/",
    "private inference params": "/*pi-private-params*/",
    "fast/ultrafast picker parameter": "/*pi-picker-fast*/",
    "service tier request field": "/*pi-service-tier-request*/",
}

PI_MAIN_NT_OLD_1 = "const n=e?.reasoningEffortValues??[],s=n[0];"
PI_MAIN_NT_NEW_1 = (
    "const n=e?.reasoningEffortValues??[],s=n[0],"
    '_piAll=["none","minimal","low","medium","high","xhigh","max"],'
    '_piStd=["none","low","medium","high","xhigh","max"],'
    "_piTiers=[..._piAll.filter((e=>_piStd.includes(e)||n.includes(e))),...n.filter((e=>!_piAll.includes(e)))];"
    "/*pi-expanded-reasoning-levels*/"
)
PI_MAIN_NT_OLD_2 = "return n.includes(o)?{tiers:n.map((t=>({id:t,value:t}))),default:o}:"
PI_MAIN_NT_NEW_2 = "return _piTiers.includes(o)?{tiers:_piTiers.map((t=>({id:t,value:t}))),default:o}:"
PI_MAIN_ROW_OLD = ",{id:t.id,providerModelId:t.providerModelId,contextWindowTokens:n,longContextThresholdTokens:s,"
PI_MAIN_ROW_NEW = (
    ''',{/*pi-service-tiers-row*/'''
    '''...Array.isArray(e?.serviceTiers)?{serviceTiers:e.serviceTiers.filter((t=>t&&"string"==typeof t.id&&""!==t.id.trim())).map((t=>{'''
    '''const _id=t.id.trim();return{id:_id,name:"string"==typeof t.name&&""!==t.name.trim()?t.name.trim():_id.charAt(0).toUpperCase()+_id.slice(1),'''
    '''...("string"==typeof t.description?{description:t.description}:{})}}))}:{},'''
    '''id:t.id,providerModelId:t.providerModelId,contextWindowTokens:n,longContextThresholdTokens:s,'''
)

PI_PROBE_OLD = "function S(e,t){return{extendedCapabilities:t,contextLength:e.contextLength,longContextThresholdTokens:e.longContextThresholdTokens,maxOutputTokens:e.maxOutputTokens,supportsVision:e.supportsVision,reasoningEffortValues:e.reasoningEffortValues,advertisedDialect:(0,I.Nz)(e.apiTypes)}}"
PI_PROBE_NEW = (
    "function S(e,t){return{extendedCapabilities:t,contextLength:e.contextLength,longContextThresholdTokens:e.longContextThresholdTokens,"
    "maxOutputTokens:e.maxOutputTokens,supportsVision:e.supportsVision,reasoningEffortValues:e.reasoningEffortValues,"
    "advertisedDialect:(0,I.Nz)(e.apiTypes),/*pi-service-tiers-probe*/"
    "...Array.isArray(e.service_tiers)?{serviceTiers:e.service_tiers}:{}}}"
)

PI_NORMALIZED_OLD = "function P(e,t){return{modelId:t,"
PI_NORMALIZED_NEW = (
    "function P(e,t){return{/*pi-service-tiers-normalized*/"
    "...Array.isArray(e.service_tiers)?{service_tiers:e.service_tiers}:{},modelId:t,"
)
PI_FETCH_MERGE_OLD = 'const o=await t.json();return(0,c.V$)(o)??"unusable-answer"'
PI_FETCH_MERGE_NEW = (
    '''const o=await t.json(),_piData=(0,c.V$)(o);/*pi-service-tiers-merge*/'''
    '''if(Array.isArray(_piData)&&_piData.some((e=>e&&(void 0===e.service_tiers||void 0===e.max_context_window))))try{'''
    '''const _piFetch=(0,i.N)(e.fetchImpl??fetch,e.mtlsCertDir),_piResp=await _piFetch(e.modelsUrl??R(e.baseUrl,"/models"),{method:"GET",headers:(0,y.AJ)(e)}),'''
    '''_piExtra=_piResp.ok?(0,c.V$)(await _piResp.json()):void 0;'''
    '''if(Array.isArray(_piExtra)){const _piExtraMap=new Map(_piExtra.filter((e=>e&&"string"==typeof e.id)).map((e=>[e.id,e])));'''
    '''for(const _item of _piData){const _x=_item&&"string"==typeof _item.id?_piExtraMap.get(_item.id):void 0;if(_x)for(const _k of ["service_tiers","max_context_window"])void 0===_item[_k]&&void 0!==_x[_k]&&(_item[_k]=_x[_k])}}'''
    '''}catch{}return _piData??"unusable-answer"'''
)

PI_FETCH_MERGE_V1 = (
    '''const o=await t.json(),_piData=(0,c.V$)(o);/*pi-service-tiers-merge*/'''
    '''if(Array.isArray(_piData)&&_piData.some((e=>e&&void 0===e.service_tiers)))try{'''
    '''const _piFetch=(0,i.N)(e.fetchImpl??fetch,e.mtlsCertDir),_piResp=await _piFetch(e.modelsUrl??R(e.baseUrl,"/models"),{method:"GET",headers:(0,y.AJ)(e)}),'''
    '''_piExtra=_piResp.ok?(0,c.V$)(await _piResp.json()):void 0;'''
    '''if(Array.isArray(_piExtra)){const _piTierMap=new Map(_piExtra.filter((e=>e&&"string"==typeof e.id&&Array.isArray(e.service_tiers))).map((e=>[e.id,e.service_tiers])));'''
    '''for(const _item of _piData)_item&&void 0===_item.service_tiers&&_piTierMap.has(_item.id)&&(_item.service_tiers=_piTierMap.get(_item.id))}'''
    '''}catch{}return _piData??"unusable-answer"'''
)

PI_CONTEXT_COMPUTE_OLD = "o=b(e.cost)??(T(e.max_context_window)?Math.floor(e.max_context_window):void 0)??b((0,r.u)(e.capabilities)?e.capabilities.cost:void 0);"
PI_CONTEXT_COMPUTE_NEW = (
    '''_piBase=T(e.context_length??e.context_window)?Math.floor(e.context_length??e.context_window):void 0,'''
    '''_piMaxRaw=T(e.max_context_window)?Math.floor(e.max_context_window):T(e.context_window)?Math.floor(e.context_window):void 0,'''
    '''_piMax=void 0!==_piMaxRaw&&(void 0===_piBase||_piMaxRaw>_piBase)?_piMaxRaw:void 0,'''
    '''_piFull=void 0!==_piMax?_piMax:_piBase,'''
    '''_piThreshold=b(e.cost)??(void 0!==_piMax&&void 0!==_piBase?_piBase:void 0)??b((0,r.u)(e.capabilities)?e.capabilities.cost:void 0),'''
    '''_piCap=void 0!==n&&void 0!==_piFull?{...n,context_length:_piFull}:n;'''
    '''/*pi-context-window-expansion*/'''
)
PI_CONTEXT_CAP_OLD = "...void 0!==n?{capabilities:n}:{},"
PI_CONTEXT_CAP_NEW = "...void 0!==_piCap?{capabilities:_piCap}:{},"
PI_CONTEXT_THRESHOLD_OLD = "...(void 0!==o?{long_context_threshold_tokens:o}:T(e.max_context_window)?{long_context_threshold_tokens:Math.floor(e.max_context_window)}:{})}}"
PI_CONTEXT_THRESHOLD_NEW = "...void 0!==_piThreshold?{long_context_threshold_tokens:_piThreshold}:{}}}"

PI_RZ_OLD = "function o(e){const t=e.longContextThresholdTokens;return void 0===t||t>=e.contextWindowTokens?{defaultTokens:e.contextWindowTokens}:{defaultTokens:t,longTokens:e.contextWindowTokens}}"
PI_RZ_NEW = (
    '''function o(e){/*pi-context-presets*/const t=e.longContextThresholdTokens,'''
    '''n=void 0===t||t>=e.contextWindowTokens?e.contextWindowTokens:t,'''
    '''i=void 0!==t&&t<e.contextWindowTokens?e.contextWindowTokens:void 0,'''
    '''s=new Set([2e5,356e3,5e5,8e5,1e6,...void 0!==i?[i]:[],n]),'''
    '''a=[...s].sort(((e,t)=>e-t)),d=new Map,l=new Set([n,...void 0!==i?[i]:[]]);'''
    '''for(const e of a){const t=r(e),o=d.get(t);(void 0===o||l.has(e)&&!l.has(o))&&d.set(t,e)}'''
    '''const c=[...d.values()].sort(((e,t)=>e-t));'''
    '''return{defaultTokens:n,...void 0!==i?{longTokens:i}:{},tokens:c,labels:c.map((e=>r(e)))}}'''
)
PI_CONTEXT_U_OLD = (
    '''function u(e){return new o.UNk({id:r.Qt,name:"Context",markdownTooltip:void 0===e.longTokens?'''
    '''"Context size the model has available.":"Context size the model has available. The larger window is billed at the provider's long-context rate.",'''
    '''parameterType:{enumParameter:{values:[{value:String(e.defaultTokens),displayName:(0,r.xF)(e.defaultTokens)},'''
    '''...void 0===e.longTokens?[]:[{value:String(e.longTokens),displayName:(0,r.xF)(e.longTokens),increasesModelCost:!0}]]}}})}'''
)
PI_CONTEXT_U_NEW = (
    '''function u(e){/*pi-context-presets-picker*/'''
    '''const t=e.tokens??[e.defaultTokens,...void 0===e.longTokens?[]:[e.longTokens]],n=e.labels??t.map((e=>(0,r.xF)(e)));'''
    '''return new o.UNk({id:r.Qt,name:"Context",markdownTooltip:"Context size the model has available.",'''
    '''parameterType:{enumParameter:{values:t.map(((t,o)=>({value:String(t),displayName:n[o]??(0,r.xF)(t),...t>e.defaultTokens?{increasesModelCost:!0}:{}})))}}})}'''
)
PI_CONTEXT_L_OLD_1 = "i=void 0===t.longTokens?[t.defaultTokens]:[t.defaultTokens,t.longTokens]"
PI_CONTEXT_L_NEW_1 = "i=t.tokens??(void 0===t.longTokens?[t.defaultTokens]:[t.defaultTokens,t.longTokens])"
PI_CONTEXT_L_OLD_2 = "...void 0!==t.longTokens&&i===t.longTokens?[(0,r.xF)(i)]:[]"
PI_CONTEXT_L_NEW_2 = "...i!==t.defaultTokens?[(0,r.xF)(i)]:[]"
PI_CONTEXT_VAL_OLD_1 = "r=[o.defaultTokens,o.longTokens].filter((e=>void 0!==e))"
PI_CONTEXT_VAL_NEW_1 = "r=(o.tokens??[o.defaultTokens,o.longTokens]).filter((e=>void 0!==e))/*pi-context-presets-validation*/"
PI_CONTEXT_VAL_OLD_2 = 'if(void 0===o.longTokens)return e;throw new u.p("private-inference-context-not-supported"'
PI_CONTEXT_VAL_NEW_2 = 'if(void 0===o.longTokens&&r.length<=1)return e;throw new u.p("private-inference-context-not-supported"'

PI_FAST_L_OLD = (
    '''function l(e,t,n){const o=e?.tiers??[void 0],i=void 0===t.longTokens?[t.defaultTokens]:[t.defaultTokens,t.longTokens];'''
    '''return o.flatMap((o=>i.map((i=>{const s=[n,...void 0!==o?[p(o)]:[],...void 0!==t.longTokens&&i===t.longTokens?[(0,r.xF)(i)]:[]].join(" "),'''
    '''d=(void 0===o||o.id===e?.default)&&i===t.defaultTokens;return{parameterValues:[...void 0!==o?[{id:a,value:o.id}]:[],{id:r.Qt,value:String(i)}],'''
    '''displayName:s,displayNameOutsidePicker:s,isMaxMode:!1,isDefaultNonMaxConfig:d,isDefaultMaxConfig:d}}))))}'''
)
PI_FAST_L_NEW = (
    '''function ft(e){return new o.UNk({id:"fast",name:"Fast",markdownTooltip:"Select the gateway service tier for this model.",'''
    '''parameterType:{enumParameter:{values:[{value:"false",displayName:"Off"},...e.map((e=>({value:e.id,'''
    '''displayName:"string"==typeof e.name&&""!==e.name.trim()?e.name.trim():e.id.charAt(0).toUpperCase()+e.id.slice(1),'''
    '''increasesModelCost:!0})))]}}})}/*pi-picker-fast*/'''
    '''function l(e,t,n,v){const o=e?.tiers??[void 0],i=void 0===t.longTokens?[t.defaultTokens]:[t.defaultTokens,t.longTokens],'''
    '''g=v?.length?[{id:"false",name:""},...v]:[void 0];return o.flatMap((o=>i.flatMap((i=>g.map((f=>{'''
    '''const s=[n,...void 0!==o?[p(o)]:[],...void 0!==t.longTokens&&i===t.longTokens?[(0,r.xF)(i)]:[],...(f&&"string"==typeof f.name&&""!==f.name?[f.name]:[])].join(" "),'''
    '''d=(void 0===o||o.id===e?.default)&&i===t.defaultTokens&&(!f||"false"===f.id);'''
    '''return{parameterValues:[...void 0!==o?[{id:a,value:o.id}]:[],{id:r.Qt,value:String(i)},...f?[{id:"fast",value:f.id}]:[]],'''
    '''displayName:s,displayNameOutsidePicker:s,isMaxMode:!1,isDefaultNonMaxConfig:d,isDefaultMaxConfig:d}}))))))}'''
)
PI_PICKER_CHUNK_OLD = "const n=function(e){return void 0!==e&&e.tiers.length>0?e:void 0}(e.effort),s=(0,r.Rz)(e),a=[...void 0!==n?[c(n)]:[],u(s)];return new o.MSu("
PI_PICKER_CHUNK_NEW = (
    '''const n=function(e){return void 0!==e&&e.tiers.length>0?e:void 0}(e.effort),s=(0,r.Rz)(e),'''
    '''f=Array.isArray(e.serviceTiers)?e.serviceTiers.filter((e=>e&&"string"==typeof e.id&&""!==e.id.trim())):[],'''
    '''a=[...void 0!==n?[c(n)]:[],u(s),...f.length>0?[ft(f)]:[]];return new o.MSu('''
)
PI_PICKER_DEFS_OLD = "parameterDefinitions:a,variants:l(n,s,e.displayName)"
PI_PICKER_DEFS_NEW = "parameterDefinitions:a,variants:l(n,s,e.displayName,f)"

PI_O_OLD = (
    '''function O(e,t){const n=t.parameters.find((e=>R.includes(e.id)&&""!==e.value))?.value,o=e.effort;if(void 0===o)return[];'''
    '''const r=n??o.default,i=o.tiers.find((e=>e.id===r));if(void 0===i)throw new u.p("private-inference-reasoning-not-supported",'''
    '''M({modelId:e.id,reasoning:{requested:r,supported:o.tiers.map((e=>e.id))}}));return[{id:g.n,value:i.value}]}'''
)
PI_O_NEW = (
    '''function O(e,t){const n=t.parameters.find((e=>R.includes(e.id)&&""!==e.value))?.value,o=e.effort,'''
    '''f=Array.isArray(e.serviceTiers)?t.parameters.find((e=>"fast"===e.id&&""!==e.value))?.value:void 0,p=[];'''
    '''if(void 0!==o){const r=n??o.default,i=o.tiers.find((e=>e.id===r));if(void 0===i)throw new u.p("private-inference-reasoning-not-supported",'''
    '''M({modelId:e.id,reasoning:{requested:r,supported:o.tiers.map((e=>e.id))}}));p.push({id:g.n,value:i.value})}'''
    '''/*pi-private-params*/if(void 0!==f&&"false"!==f&&e.serviceTiers.some((e=>e.id===f)))p.push({id:"fast",value:f});return p}'''
)

PI_FE_PREFIX_OLD = (
    '''if(function(e,{apiBackend:t,modelParameters:n,configuredEffortValues:o,includeEncryptedReasoningContent:r,maxOutputTokens:i}){'''
    '''if(!(0,qe.u)(e))return;if(delete e.temperature,delete e.reasoningEffort,"chat_completions"===t)return void '''
    '''function(e,{modelParameters:t,configuredEffortValues:n,maxOutputTokens:o}){if(!(0,qe.u)(e))return;const r=rt(t);'''
    '''void 0!==r&&("none"!==r&&void 0!==n&&n.includes(r)?e.reasoning_effort=r:delete e.reasoning_effort);'''
)
PI_FE_PREFIX_NEW = (
    '''if(function(e,{apiBackend:t,modelParameters:n,configuredEffortValues:o,configuredServiceTiers:svcTiers,'''
    '''includeEncryptedReasoningContent:r,maxOutputTokens:i}){if(!(0,qe.u)(e))return;'''
    '''delete e.temperature,delete e.reasoningEffort;'''
    '''{const _fastVal=(n??[]).find((e=>"fast"===e.id))?.value;'''
    '''void 0!==_fastVal&&"false"!==_fastVal&&""!==_fastVal&&Array.isArray(svcTiers)&&svcTiers.includes(_fastVal)'''
    '''?e.service_tier=_fastVal:delete e.service_tier}/*pi-service-tier-request*/'''
    '''if("chat_completions"===t)return void function(e,{modelParameters:t,configuredEffortValues:n,maxOutputTokens:o}){'''
    '''if(!(0,qe.u)(e))return;const r=rt(t);void 0!==r&&("none"!==r&&void 0!==n&&n.includes(r)?e.reasoning_effort=r:delete e.reasoning_effort);'''
)
PI_Q_OLD = "q={apiBackend:o,modelParameters:t.modelParameters,configuredEffortValues:t.configuredEffortValues,includeEncryptedReasoningContent:$,maxOutputTokens:t.maxOutputTokens,replayInput:O}"
PI_Q_NEW = "q={apiBackend:o,modelParameters:t.modelParameters,configuredEffortValues:t.configuredEffortValues,configuredServiceTiers:t.configuredServiceTiers,includeEncryptedReasoningContent:$,maxOutputTokens:t.maxOutputTokens,replayInput:O}"
PI_RN_OLD = "...void 0===r.model.effort?{}:{configuredEffortValues:r.model.effort.tiers.map((e=>e.value))},includeEncryptedReasoningContent:r.model.supportsPersistedReasoning,"
PI_RN_NEW = "...void 0===r.model.effort?{}:{configuredEffortValues:r.model.effort.tiers.map((e=>e.value))},...Array.isArray(r.model.serviceTiers)?{configuredServiceTiers:r.model.serviceTiers.map((e=>e.id))}:{},includeEncryptedReasoningContent:r.model.supportsPersistedReasoning,"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def checksum(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii").rstrip("=")


def toml_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def node_exe() -> str | None:
    return shutil.which("node")


def node_check(paths: list[Path]) -> list[str]:
    exe = node_exe()
    if exe is None:
        return [f"node not found; skipped syntax check for {len(paths)} files"]
    errors: list[str] = []
    for path in paths:
        proc = subprocess.run(
            [exe, "--check", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            detail = " | ".join(line.strip() for line in proc.stdout.splitlines() if line.strip())[:600]
            errors.append(f"{path}: {detail}")
    return errors


# ------------------------------------------------------------------ provider/config


def unquote_yaml(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def load_provider(name: str | None) -> tuple[str, str, str]:
    if not PROVIDERS.is_file():
        raise SystemExit(f"providers file not found: {PROVIDERS}")
    text = PROVIDERS.read_text(encoding="utf-8")
    active = re.search(r"(?m)^active:\s*(\S+)\s*$", text)
    target = name or (active.group(1) if active else None)
    if not target:
        raise SystemExit("no active provider in providers.yaml; pass --provider")
    block = re.search(r"(?m)^  " + re.escape(target) + r":\s*\n((?:    .*\n?)+)", text)
    if not block:
        raise SystemExit(f"provider {target!r} not found in {PROVIDERS}")
    body = block.group(1)
    base = re.search(r"(?m)^\s+base_url:\s*(.+?)\s*$", body)
    key = re.search(r"(?m)^\s+api_key:\s*(.+?)\s*$", body)
    if not base or not key:
        raise SystemExit(f"provider {target!r} needs base_url and api_key")
    return target, unquote_yaml(base.group(1)), unquote_yaml(key.group(1))


def build_toml(base_url: str, api_backend: str) -> str:
    """Dynamic gateway config: Cursor fetches /models and picks up all Magpie models."""
    lines = [
        "# Local override for Cursor Private Inference: use the local Magpie gateway.",
        "# No manual gateway/key setup in the UI.",
        "",
        "[models]",
        "auto_review_with_turn_model = true",
        "inference_idle_timeout_secs = 300",
        "",
        "[features]",
        "web_fetch = true",
        "",
        "[model_providers.magpie]",
        f"base_url = {toml_string(base_url)}",
        f"api_backend = {toml_string(api_backend)}",
        'auth_provider = "magpie"',
        "show_listed_models = true",
        "",
        "[auth_provider.magpie]",
        f"command = {toml_string(r'C:\Windows\System32\cmd.exe')}",
        'args = ["/d", "/c", "type", ' + toml_string(str(KEY_FILE)) + "]",
        "token_ttl_secs = 3600",
        "timeout_secs = 10",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ checksums


def update_product_checksums(app: Path, product_text: str, changed_out: dict[str, bytes]) -> str:
    product = json.loads(product_text)
    checksums = product.get("checksums") or {}
    text = product_text
    for rel_out, data in changed_out.items():
        if rel_out not in checksums:
            continue
        old = checksums[rel_out]
        new = checksum(data)
        if old == new:
            continue
        old_frag = f'"{rel_out}": "{old}"'
        new_frag = f'"{rel_out}": "{new}"'
        if text.count(old_frag) != 1:
            raise SystemExit(f"could not locate checksum entry for {rel_out}")
        text = text.replace(old_frag, new_frag, 1)
    return text


def verify_checksums(app: Path) -> list[str]:
    product = json.loads((app / "product.json").read_text(encoding="utf-8"))
    bad: list[str] = []
    for rel, expected in (product.get("checksums") or {}).items():
        path = app / "out" / rel.replace("/", os.sep)
        try:
            actual = checksum(path.read_bytes())
        except OSError:
            bad.append(f"{rel}: missing")
            continue
        if actual != expected:
            bad.append(f"{rel}: mismatch")
    return bad


def extension_hash_status(app: Path) -> tuple[str, str | None]:
    always_path = app / "extensions/cursor-always-local/dist/main.js"
    host_path = app / "out/vs/workbench/api/node/extensionHostProcess.js"
    if not always_path.is_file() or not host_path.is_file():
        return "missing", None
    host_text = host_path.read_text(encoding="utf-8", errors="replace")
    match = re.search(
        r'"anysphere\.cursor-always-local":\{dist:\{[^}]*"main\.js":"([0-9a-f]{64})"', host_text
    )
    if not match:
        return "unknown", None
    actual = sha256(always_path.read_bytes())
    return ("OK" if actual == match.group(1) else "mismatch"), actual


# ------------------------------------------------------------------ patch engine


def find_bundles(app: Path) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for base_name in ("out", "extensions"):
        base = app / base_name
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d != "node_modules"]
            for name in files:
                if not name.endswith(".js"):
                    continue
                path = Path(root) / name
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                match = LOCALMODE_RE.search(data)
                if match:
                    found.append((path, match.group(1).decode("ascii")))
    return sorted(found, key=lambda item: str(item[0]))


def _replace_once(text: str, old: str, new: str, rel: str) -> str:
    if old in text:
        if text.count(old) != 1:
            raise SystemExit(f"anchor count {text.count(old)} in {rel}: {old[:70]}")
        return text.replace(old, new, 1)
    if not new or new in text:
        return text
    raise SystemExit(f"anchor not found and not patched in {rel}: {old[:70]}")


def patch_admission(text: str, rel: str) -> str:
    if ADMISSION_FINAL in text:
        return text
    start = text.find(ADMISSION_NAME)
    if start < 0:
        raise SystemExit(f"usage admission module not found in {rel}")
    end = text.find(ADMISSION_NEXT, start)
    if end < 0:
        raise SystemExit(f"usage admission module end not found in {rel}")
    return text[:start] + ADMISSION_FINAL + text[end:]


def _replace_marked(text: str, rel: str, marker: str, pairs: list[tuple[str, str]]) -> str:
    if marker in text:
        return text
    for old, new in pairs:
        if text.count(old) != 1:
            raise SystemExit(f"anchor count {text.count(old)} in {rel}: {old[:90]}")
        text = text.replace(old, new, 1)
    return text


def patch_private_inference_main(text: str, rel: str) -> str:
    if PI_MARKERS["expanded reasoning levels"] not in text:
        text = _replace_marked(
            text,
            rel,
            PI_MARKERS["expanded reasoning levels"],
            [(PI_MAIN_NT_OLD_1, PI_MAIN_NT_NEW_1), (PI_MAIN_NT_OLD_2, PI_MAIN_NT_NEW_2)],
        )
    text = _replace_marked(
        text,
        rel,
        PI_MARKERS["service tier model row"],
        [(PI_MAIN_ROW_OLD, PI_MAIN_ROW_NEW)],
    )
    return text


def patch_private_inference_3905(text: str, rel: str) -> str:
    if PI_FETCH_MERGE_NEW not in text:
        if PI_FETCH_MERGE_OLD in text:
            text = _replace_marked(text, rel, PI_MARKERS["service tier auth merge"], [(PI_FETCH_MERGE_OLD, PI_FETCH_MERGE_NEW)])
        elif PI_FETCH_MERGE_V1 in text:
            text = text.replace(PI_FETCH_MERGE_V1, PI_FETCH_MERGE_NEW, 1)
        else:
            raise SystemExit(f"missing service tier merge anchor in {rel}")
    text = _replace_marked(
        text,
        rel,
        PI_MARKERS["context window expansion"],
        [(PI_CONTEXT_COMPUTE_OLD, PI_CONTEXT_COMPUTE_NEW), (PI_CONTEXT_CAP_OLD, PI_CONTEXT_CAP_NEW), (PI_CONTEXT_THRESHOLD_OLD, PI_CONTEXT_THRESHOLD_NEW)],
    )
    text = _replace_marked(text, rel, PI_MARKERS["context presets"], [(PI_RZ_OLD, PI_RZ_NEW)])
    text = _replace_marked(
        text,
        rel,
        PI_MARKERS["context presets picker"],
        [(PI_CONTEXT_U_OLD, PI_CONTEXT_U_NEW), (PI_CONTEXT_L_OLD_1, PI_CONTEXT_L_NEW_1), (PI_CONTEXT_L_OLD_2, PI_CONTEXT_L_NEW_2)],
    )
    text = _replace_marked(
        text,
        rel,
        PI_MARKERS["context presets validation"],
        [(PI_CONTEXT_VAL_OLD_1, PI_CONTEXT_VAL_NEW_1), (PI_CONTEXT_VAL_OLD_2, PI_CONTEXT_VAL_NEW_2)],
    )
    text = _replace_marked(text, rel, PI_MARKERS["service tier normalized"], [(PI_NORMALIZED_OLD, PI_NORMALIZED_NEW)])
    text = _replace_marked(text, rel, PI_MARKERS["service tier probe"], [(PI_PROBE_OLD, PI_PROBE_NEW)])
    text = _replace_marked(
        text,
        rel,
        PI_MARKERS["fast/ultrafast picker parameter"],
        [(PI_PICKER_CHUNK_OLD, PI_PICKER_CHUNK_NEW), (PI_PICKER_DEFS_OLD, PI_PICKER_DEFS_NEW), (PI_FAST_L_OLD, PI_FAST_L_NEW)],
    )
    text = _replace_marked(text, rel, PI_MARKERS["private inference params"], [(PI_O_OLD, PI_O_NEW)])
    text = _replace_marked(
        text,
        rel,
        PI_MARKERS["service tier request field"],
        [(PI_FE_PREFIX_OLD, PI_FE_PREFIX_NEW), (PI_Q_OLD, PI_Q_NEW), (PI_RN_OLD, PI_RN_NEW)],
    )
    return text


class Workspace:
    def __init__(self, app: Path):
        self.app = app
        self.originals: dict[Path, bytes] = {}

    def original(self, path: Path) -> bytes:
        if path not in self.originals:
            self.originals[path] = path.read_bytes()
        return self.originals[path]

    def rel(self, path: Path) -> str:
        return path.relative_to(self.app).as_posix()


def apply_workspace(app: Path) -> tuple[dict[Path, bytes], dict[Path, bytes], dict[str, bytes]]:
    ws = Workspace(app)
    current: dict[Path, bytes] = {}

    def get(path: Path) -> bytes:
        if path not in current:
            current[path] = ws.original(path)
        return current[path]

    # 1. localMode flags
    for path, flag in find_bundles(app):
        if flag == "!1":
            data = ws.original(path)
            updated, count = LOCALMODE_RE.subn(lambda m: LOCALMODE_TRUE, data)
            if count != 1:
                raise SystemExit(f"unexpected localMode anchor count in {path}: {count}")
            current[path] = updated

    # 2. exact content replacements (team gates, daemon membership)
    by_rel: dict[str, list[tuple[str, str]]] = {}
    for rel, old, new in REPLACEMENTS:
        by_rel.setdefault(rel, []).append((old, new))
    for rel, pairs in by_rel.items():
        path = app / rel
        if not path.is_file():
            raise SystemExit(f"missing target {path}")
        text = get(path).decode("utf-8")
        for old, new in pairs:
            text = _replace_once(text, old, new, rel)
        current[path] = text.encode("utf-8")

    # 2b. daemon membership
    dpath = app / DAEMON_REL
    if not dpath.is_file():
        raise SystemExit(f"missing target {dpath}")
    dtext = get(dpath).decode("utf-8")
    if DAEMON_PATCHED not in dtext:
        dtext = _replace_once(dtext, DAEMON_ANCHOR, DAEMON_PATCHED, DAEMON_REL)
    current[dpath] = dtext.encode("utf-8")

    # 2c. private inference reasoning expansion + service tier/model row in main.js
    p_main = app / "extensions/cursor-agent-host/dist/main.js"
    if not p_main.is_file():
        raise SystemExit(f"missing target {p_main}")
    main_rel = "extensions/cursor-agent-host/dist/main.js"
    main_text = get(p_main).decode("utf-8")
    main_text = patch_private_inference_main(main_text, main_rel)
    current[p_main] = main_text.encode("utf-8")

    # 3. local admission + local prompt metadata + picker/service tiers in 3905.js
    p3905 = app / "extensions/cursor-agent-host/dist/3905.js"
    if not p3905.is_file():
        raise SystemExit(f"missing target {p3905}")
    text = get(p3905).decode("utf-8")
    text = patch_admission(text, "extensions/cursor-agent-host/dist/3905.js")
    text = patch_private_inference_3905(text, "extensions/cursor-agent-host/dist/3905.js")
    current[p3905] = text.encode("utf-8")

    # 4. keep the cursor-always-local expected hash in extensionHostProcess.js in sync
    always_path = app / "extensions/cursor-always-local/dist/main.js"
    ext_host_path = app / "out/vs/workbench/api/node/extensionHostProcess.js"
    if always_path.is_file() and ext_host_path.is_file():
        always_hash = sha256(ws.original(always_path))
        host_text = get(ext_host_path).decode("utf-8")
        pattern = re.compile(r'("anysphere\.cursor-always-local":\{dist:\{[^}]*"main\.js":")([0-9a-f]{64})(")')
        if pattern.search(host_text):
            next_host, count = pattern.subn(lambda m: m.group(1) + always_hash + m.group(3), host_text, count=1)
            if count != 1:
                raise SystemExit("could not update always-local expected hash")
            current[ext_host_path] = next_host.encode("utf-8")

    changed = {p: data for p, data in current.items() if data != ws.original(p)}

    # 5. update product.json checksum entries for every changed out/ file
    product_path = app / "product.json"
    original_product = product_path.read_text(encoding="utf-8")
    changed_out: dict[str, bytes] = {}
    for path, data in changed.items():
        rel = path.relative_to(app).as_posix()
        if rel.startswith("out/"):
            changed_out[rel[len("out/"):]] = data
    new_product = update_product_checksums(app, original_product, changed_out)
    if new_product != original_product:
        ws.original(product_path)
        changed[product_path] = new_product.encode("utf-8")

    # 6. syntax-check all changed .js files using a .js temp name
    if changed:
        tmp_dir = app / ".localmode-check"
        tmp_dir.mkdir(exist_ok=True)
        try:
            tmp_paths: list[Path] = []
            for path, data in changed.items():
                if path.suffix != ".js":
                    continue
                tmp = tmp_dir / (path.parent.name + "_" + path.name)
                tmp.write_bytes(data)
                tmp_paths.append(tmp)
            errors = node_check(tmp_paths)
            if errors:
                raise SystemExit("node --check failed:\n" + "\n".join(errors))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return changed, ws.originals, changed_out


# ------------------------------------------------------------------ status


def marker_checks(app: Path) -> tuple[list[str], list[str]]:
    ok: list[str] = []
    bad: list[str] = []
    bundles = find_bundles(app)
    patched = sum(1 for _, flag in bundles if flag == "!0")
    (ok if bundles and patched == len(bundles) else bad).append(f"localMode bundles: {patched}/{len(bundles)}")
    dtext = (app / DAEMON_REL).read_text(encoding="utf-8", errors="replace") if (app / DAEMON_REL).is_file() else ""
    for label, cond in [
        ("daemon membership", DAEMON_PATCHED in dtext),
        ("daemon team gates", 'function teamEnablementForTurn(membership){return"enabled"}' in dtext and 'function teamEnablementAtActivation(membership,configFilePresent){return"enabled"}' in dtext),
    ]:
        (ok if cond else bad).append(label)
    for rel, old, new in REPLACEMENTS:
        if rel == DAEMON_REL:
            continue
        path = app / rel
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        cond = bool(new) and new in text and old not in text
        if not new:
            cond = old not in text
        (ok if cond else bad).append(f"{rel}:{'team' if new else 'removed check'}")
    p3905 = app / "extensions/cursor-agent-host/dist/3905.js"
    t3905 = p3905.read_text(encoding="utf-8", errors="replace") if p3905.is_file() else ""
    (ok if ADMISSION_FINAL in t3905 else bad).append("3905.js local admission + prompt metadata")
    pmain = app / "extensions/cursor-agent-host/dist/main.js"
    tmain = pmain.read_text(encoding="utf-8", errors="replace") if pmain.is_file() else ""
    marker_sources = {
        "expanded reasoning levels": tmain,
        "service tier model row": tmain,
        "service tier normalized": t3905,
        "service tier auth merge": t3905,
        "context window expansion": t3905,
        "context presets": t3905,
        "context presets picker": t3905,
        "context presets validation": t3905,
        "service tier probe": t3905,
        "private inference params": t3905,
        "fast/ultrafast picker parameter": t3905,
        "service tier request field": t3905,
    }
    for label, marker in PI_MARKERS.items():
        (ok if marker in marker_sources[label] else bad).append(f"3905/main.js {label}")
    eh, _ = extension_hash_status(app)
    (ok if eh == "OK" else bad).append(f"always-local extension hash: {eh}")
    chk = verify_checksums(app)
    (ok if not chk else bad).append("product.json checksums" + ("" if not chk else ": " + "; ".join(chk)))
    pi_ok = PI_CONFIG.is_file() and "show_listed_models = true" in PI_CONFIG.read_text(encoding="utf-8", errors="replace")
    (ok if pi_ok else bad).append("private-inference.toml (dynamic /models)")
    key_ok = KEY_FILE.is_file() and KEY_FILE.stat().st_size > 0
    (ok if key_ok else bad).append("private-inference.key")
    return ok, bad


def cmd_status(app: Path) -> int:
    ok, bad = marker_checks(app)
    for item in ok:
        print("OK   ", item)
    for item in bad:
        print("FAIL ", item)
    if PI_CONFIG.is_file():
        for line in PI_CONFIG.read_text(encoding="utf-8").splitlines():
            if line.startswith(("base_url", "api_backend", "show_listed_models")):
                print("  " + line)
    print("status:", "OK" if not bad else "INCOMPLETE")
    return 0 if not bad else 1


# ------------------------------------------------------------------ apply


def cmd_apply(app: Path, args: argparse.Namespace) -> int:
    if not (app / "product.json").is_file():
        raise SystemExit(f"not a Cursor app directory: {app}")
    changed, originals, changed_out = apply_workspace(app)

    provider_name, base_url, api_key = load_provider(args.provider)
    if args.base_url:
        base_url = args.base_url
    if args.api_key:
        api_key = args.api_key
    toml_text = build_toml(base_url, args.api_backend)
    key_bytes = api_key.strip().encode("utf-8")

    config_changed = not PI_CONFIG.is_file() or PI_CONFIG.read_text(encoding="utf-8") != toml_text
    key_changed = not KEY_FILE.is_file() or KEY_FILE.read_bytes() != key_bytes

    if not changed and not config_changed and not key_changed:
        print("already patched and configured; nothing to do")
        return cmd_status(app)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = BACKUP_ROOT / f"localmode-{stamp}"
    files_backup = backup_dir / "files"
    files_backup.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, object] = {
        "appRoot": str(app),
        "appliedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "backupDir": str(backup_dir),
        "provider": provider_name,
        "baseUrl": base_url,
        "files": [],
        "privateInferenceConfig": None,
        "keyFile": None,
    }

    for path, data in changed.items():
        rel = path.relative_to(app).as_posix()
        before = originals.get(path, path.read_bytes())
        dst = files_backup / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(before)
        if path.name == "product.json":
            (backup_dir / "product.json").write_bytes(before)
        manifest["files"].append(
            {"rel": rel, "sha256_before": sha256(before), "sha256_after": sha256(data)}
        )
        tmp = path.with_name(path.name + ".localmode.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    if config_changed:
        PI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        before = PI_CONFIG.read_bytes() if PI_CONFIG.is_file() else None
        if before is not None:
            (backup_dir / "private-inference.toml.before").write_bytes(before)
        manifest["privateInferenceConfig"] = {
            "path": str(PI_CONFIG),
            "hadBefore": before is not None,
            "created": before is None,
        }
        tmp = PI_CONFIG.with_name(PI_CONFIG.name + ".tmp")
        tmp.write_text(toml_text, encoding="utf-8")
        os.replace(tmp, PI_CONFIG)

    if key_changed:
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        before = KEY_FILE.read_bytes() if KEY_FILE.is_file() else None
        if before is not None:
            (backup_dir / "private-inference.key.before").write_bytes(before)
        manifest["keyFile"] = {
            "path": str(KEY_FILE),
            "hadBefore": before is not None,
            "created": before is None,
        }
        tmp = KEY_FILE.with_name(KEY_FILE.name + ".tmp")
        tmp.write_bytes(key_bytes)
        os.replace(tmp, KEY_FILE)

    original_checksums = json.loads((app / "product.json").read_text(encoding="utf-8")).get("checksums", {})
    manifest["checksums"] = {
        rel: {"from": original_checksums[rel], "to": checksum(data)}
        for rel, data in changed_out.items()
        if rel in original_checksums and original_checksums[rel] != checksum(data)
    }
    (backup_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"backup: {backup_dir}")
    print(f"patched files: {len(changed)}")
    print(f"private-inference: {PI_CONFIG} (dynamic /models from {base_url})")
    print(f"provider: {provider_name} -> {base_url}")
    return cmd_status(app)


# ------------------------------------------------------------------ restore


def cmd_restore(app: Path, args: argparse.Namespace) -> int:
    backups = sorted(BACKUP_ROOT.glob("localmode-*"), key=lambda p: p.name, reverse=True)
    target: Path | None = None
    manifest: dict[str, object] = {}
    for candidate in backups:
        manifest_path = candidate / "manifest.json"
        if not manifest_path.is_file():
            continue
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if data.get("files"):
            target, manifest = candidate, data
            break
    if target is None:
        raise SystemExit(f"no localmode backup with patched files under {BACKUP_ROOT}")
    restored = 0
    for entry in manifest.get("files", []):
        rel = str(entry["rel"])
        src = target / "files" / rel
        dst = app / rel
        if not src.is_file():
            raise SystemExit(f"missing backup file: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".restore.tmp")
        tmp.write_bytes(src.read_bytes())
        os.replace(tmp, dst)
        restored += 1
    cfg = manifest.get("privateInferenceConfig")
    if isinstance(cfg, dict):
        path = Path(str(cfg["path"]))
        if cfg.get("hadBefore"):
            before = target / "private-inference.toml.before"
            if before.is_file():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(before.read_bytes())
        elif cfg.get("created") and path.is_file():
            path.unlink()
    key = manifest.get("keyFile")
    if isinstance(key, dict):
        path = Path(str(key["path"]))
        if key.get("hadBefore"):
            before = target / "private-inference.key.before"
            if before.is_file():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(before.read_bytes())
        elif key.get("created") and path.is_file():
            path.unlink()
    print(f"restored {restored} file(s) from {target}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--status", action="store_true", help="show patch status")
    parser.add_argument("--restore", action="store_true", help="restore files from the latest backup")
    parser.add_argument("--app-dir", default=os.environ.get("CURSOR_APP_DIR", str(DEFAULT_APP)))
    parser.add_argument("--provider", help="provider name in providers.yaml (default: active)")
    parser.add_argument("--base-url", help="override provider base URL")
    parser.add_argument("--api-key", help="override provider API key")
    parser.add_argument("--api-backend", default="responses", choices=["responses", "chat_completions", "messages"])
    args = parser.parse_args()
    app = Path(args.app_dir)
    if args.restore:
        return cmd_restore(app, args)
    if args.status:
        return cmd_status(app)
    return cmd_apply(app, args)


if __name__ == "__main__":
    sys.exit(main())
