"""The JavaScript half of the patch: one small, reversible hook in the voice module's ``index.js``.

Discord's ``index.js`` (next to ``discord_voice.node``) wraps every voice connection in
``bindConnectionInstance`` and forwards ``setTransportOptions(options)`` to the native
module. Those options carry the encoder setup the client asks for. We replace that one
property with the same call fed through a tiny function that can adjust the options
(see :data:`JS_PATCHES`) and, when a trace flag file exists, log what it saw and changed.

Properties that matter for safety (all covered by tests/test_jspatch.py):

* the edit is located by an exact anchor string that must occur exactly once;
* the injected code sits between ``/*stereopatch:begin v1*/`` and ``/*stereopatch:end*/``
  on a single line, so :func:`unhook` gives back the original text byte for byte;
* the hook never changes behaviour when it cannot understand the options: any exception or
  non-object argument passes the original options through untouched;
* nothing here touches the disk or the network - the trace file is written by the *hook*,
  only when ``trace.on`` exists in the StereoPatch folder.

This module is pure (text in, text out). File handling, backups and manifests live in
``engine.py`` next to the native patch so both halves share the same safety rules.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

JS_NAME = "index.js"
ENV_HOME = "STEREOPATCH_HOME"            # same override the licence code honours
TRACE_FLAG = "trace.on"
TRACE_LOG = "transport-trace.log"
TRACE_MAX_BYTES = 200_000                # the hook stops writing once the log reaches this size

# Exactly one occurrence in Discord's index.js (``bindConnectionInstance``). The hook replaces
# the *call argument*; the surrounding text is rebuilt from this constant.
ANCHOR = "setTransportOptions: (options) => instance.setTransportOptions(options),"
_ANCHOR_HEAD = "setTransportOptions: (options) => instance.setTransportOptions("
_ANCHOR_TAIL = "),"
assert ANCHOR == _ANCHOR_HEAD + "options" + _ANCHOR_TAIL

BEGIN = "/*stereopatch:begin v1*/"
END = "/*stereopatch:end*/"
_REGION = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END), re.DOTALL)
_MOD = re.compile(r"/\*stereopatch:mod ([a-z0-9-]+)\*/")

BITRATE_TARGET = 256_000                 # bits/s, only ever *raises* encodingVoiceBitRate


@dataclass(frozen=True)
class JsPatch:
    """One switchable behaviour of the hook. Duck-types :class:`stereopatch.signatures.Signature`
    for selection (``id``, ``feature``, ``default``) so ``--features`` / ``--only`` work alike."""

    id: str
    feature: str
    description: str
    snippet: str                          # single line of JS, runs with ``o`` = a copy of the options
    default: bool = True
    status: str = "unverified"
    builds: tuple[str, ...] = ()
    notes: str = ""


JS_PATCHES: tuple[JsPatch, ...] = (
    JsPatch(
        id="js-stereo-channels",
        feature="stereo",
        description="Ask the voice engine for a 2-channel audio encoder in setTransportOptions.",
        snippet=("if (o.audioEncoder && typeof o.audioEncoder === 'object') "
                 "{ o.audioEncoder = Object.assign({}, o.audioEncoder, { channels: 2 }); }"),
        notes=("Discord often already sends channels: 2, in which case this is a no-op; the "
               "trace (`stereopatch trace on`) shows what is really sent. The native "
               "stereo-* signatures are what make the encoder actually produce stereo."),
    ),
    JsPatch(
        id="js-bitrate-target",
        feature="bitrate",
        description=f"Raise encodingVoiceBitRate to at least {BITRATE_TARGET // 1000} kbps "
                    "(never lowers it).",
        snippet=(f"if (typeof o.encodingVoiceBitRate === 'number' && o.encodingVoiceBitRate < {BITRATE_TARGET}) "
                 f"{{ o.encodingVoiceBitRate = {BITRATE_TARGET}; }}"),
        default=False,
        notes=("Opt-in. Only touches the field named encodingVoiceBitRate; audioEncoder.rate is "
               "left alone because its meaning is not confirmed."),
    ),
)
_BY_ID = {p.id: p for p in JS_PATCHES}


def trace_dir() -> Path:
    """Where the trace flag and log live: %APPDATA%\\StereoPatch (or $STEREOPATCH_HOME)."""
    override = os.environ.get(ENV_HOME)
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    return (Path(appdata) if appdata else Path.home() / "AppData" / "Roaming") / "StereoPatch"


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
def render_hook(active: set[str] | frozenset[str], trace_directory: str | Path) -> str:
    """The text that replaces :data:`ANCHOR` when the modules in ``active`` are on."""
    mods = " ".join(f"/*stereopatch:mod {p.id}*/ {p.snippet}" for p in JS_PATCHES if p.id in active)
    tdir = json.dumps(str(trace_directory))
    flag, log, cap = json.dumps(TRACE_FLAG), json.dumps(TRACE_LOG), TRACE_MAX_BYTES
    trace = (
        "try { const d = " + tdir + "; if (fs.existsSync(path.join(d, " + flag + "))) { "
        "const f = path.join(d, " + log + "); "
        "const snap = (x) => ({ keys: Object.keys(x), audioEncoder: x.audioEncoder, "
        "encodingVoiceBitRate: x.encodingVoiceBitRate, fec: x.fec, packetLossRate: x.packetLossRate }); "
        "if (!fs.existsSync(f) || fs.statSync(f).size < " + str(cap) + ") "
        "{ fs.appendFileSync(f, JSON.stringify({ t: new Date().toISOString(), before: snap(o0), after: snap(o) }) + '\\n'); } } } "
        "catch (e) { }"
    )
    guard = ("if (!o0 || typeof o0 !== 'object' || Array.isArray(o0) || "
             "(Object.getPrototypeOf(o0) !== Object.prototype && Object.getPrototypeOf(o0) !== null)) "
             "{ return o0; }")      # only plain objects are ever touched
    body = (f"((o0) => {{ {guard} let o = o0; "
            f"try {{ o = Object.assign({{}}, o0); {mods} {trace} }} catch (e) {{ o = o0; }} return o; }})(options)")
    return f"{_ANCHOR_HEAD}{BEGIN}{body}{END}{_ANCHOR_TAIL}"


# ---------------------------------------------------------------------------
# inspecting / editing text
# ---------------------------------------------------------------------------
@dataclass
class HookState:
    """What ``index.js`` looks like right now."""

    problem: str | None = None            # None, "no_match" or "ambiguous"
    detail: str = ""
    hooked: bool = False
    modules: frozenset[str] = frozenset()  # module ids currently in the hook
    base: str = ""                         # the text with any hook removed (the original)


def unhook(text: str) -> str:
    """Remove our hook (if any), restoring the original argument. Idempotent."""
    return _REGION.sub("options", text)


def inspect(text: str) -> HookState:
    begins, ends = text.count(BEGIN), text.count(END)
    if begins != ends or begins > 1:
        return HookState("ambiguous", f"hook markers are damaged ({begins} begin, {ends} end); "
                                      "restore the original index.js first")
    hooked = begins == 1
    modules: frozenset[str] = frozenset()
    if hooked:
        m = _REGION.search(text)
        if m is None:
            return HookState("ambiguous", "hook begin marker has no matching end marker; "
                                          "restore the original index.js first")
        modules = frozenset(i for i in _MOD.findall(m.group(0)) if i in _BY_ID)
    base = unhook(text)
    n = base.count(ANCHOR)
    if n == 0:
        return HookState("no_match", "anchor not found in index.js (Discord changed this file)",
                         hooked, modules, base)
    if n > 1:
        return HookState("ambiguous", f"anchor found {n} times in index.js, expected 1",
                         hooked, modules, base)
    return HookState(None, "", hooked, modules, base)


def plan(text: str, wanted: list[str], trace_directory: str | Path
         ) -> tuple[dict[str, tuple[str, str]], str | None]:
    """Decide what happens for the modules in ``wanted``.

    Returns ``({id: (status, detail)}, new_text)``; ``new_text`` is None when nothing changes.
    Modules already present stay (the result is the union), so patching with another feature
    later adds to the hook instead of replacing it.
    """
    state = inspect(text)
    if state.problem is not None:
        return {i: (state.problem, state.detail) for i in wanted}, None
    results: dict[str, tuple[str, str]] = {}
    add: set[str] = set()
    for i in wanted:
        if i in state.modules:
            results[i] = ("already", "hook already present in index.js")
        else:
            results[i] = ("applied", "hook will be added to index.js")
            add.add(i)
    if not add:
        return results, None
    active = set(state.modules) | add
    return results, state.base.replace(ANCHOR, render_hook(active, trace_directory), 1)


def module_ids(text: str) -> frozenset[str]:
    """Modules currently active in ``text`` (empty when not hooked or damaged)."""
    state = inspect(text)
    return state.modules if state.problem is None else frozenset()
