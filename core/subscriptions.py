"""Subscription display preferences. Provider data never edits the local settings."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile

from .codex_activity import plan_labels
from .config import default_user_config_path


PROVIDERS = {"codex": "ChatGPT", "gemini": "Gemini"}
CYCLES = {"": "", "monthly": "（月）", "annual": "（年）"}
SUGGESTIONS = {
    "codex": ["Free", "Go", "Plus", "Pro", "Pro 5x", "Pro 20x", "Business", "Enterprise", "Edu"],
    "gemini": ["Free", "Plus", "Pro", "Ultra"],
}
_OTHER = {"codex": ["Pro Lite", "Pro Max", "Team", "Edu Plus", "Edu Pro"], "gemini": []}


def _slug(value):
    return re.sub(r"[\s_-]+", "", value.casefold()) if isinstance(value, str) else ""


def _cycle(row):
    for key in ("billing_cycle", "billingCycle", "billingPeriod", "billing_period"):
        value = _slug(row.get(key))
        if value in ("month", "monthly"):
            return "monthly"
        if value in ("year", "yearly", "annual", "annually"):
            return "annual"
    return ""


def detect_plan(provider, *rows):
    """Use an explicit subscription field, never quota sizes, model names, email or prose."""
    choices = {_slug(x): x for x in SUGGESTIONS[provider] + _OTHER[provider]}
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in ("planType", "plan_type", "subscriptionTier", "subscription_tier",
                    "plan", "subscription", "accountTier", "account_tier", "tier"):
            value = row.get(key)
            details = value if isinstance(value, dict) else {}
            if details:
                value = details.get("planType") or details.get("plan") or details.get("name") or details.get("id")
            name = _slug(value)
            prefixes = ("chatgpt",) if provider == "codex" else ("googleai", "googleoneai", "gemini")
            for prefix in prefixes:
                if name.startswith(prefix):
                    name = name[len(prefix):]
                    break
            if name in choices:
                return choices[name] + CYCLES[_cycle(details) or _cycle(row)]
    return ""


def reference_label(card):
    name = card.get("plan")
    if not isinstance(name, str) or not name.strip() or not name.isprintable():
        return ""
    name = name.strip()
    prefix = name[:2]
    cycle = _cycle(card)
    if prefix in ("年费", "月费"):
        cycle = "annual" if prefix == "年费" else "monthly"
        name = name[2:].strip()
    if not name or len(name) > 24:
        return ""
    if re.search(r"（[年月]）$|(?:^|\s)(annual|monthly|yearly)\b", name, re.I):
        return name
    return name + CYCLES[cycle]


def subscription_view(cfg, cards, detected):
    """Manual setting > reported tier > explicit subscription reference. Do not invent billing cycles."""
    manual = plan_labels(cfg)
    labels, sources, automatic = {}, {}, {}
    for provider in PROVIDERS:
        reported = detected.get(provider)
        local = next((reference_label(c) for c in cards if c.get("provider") == provider and c.get("plan")), "")
        # A local cycle can refine the same tier, but must never be copied across different plans.
        if reported and local and local in (reported + "（月）", reported + "（年）"):
            reported, local = "", local
        automatic[provider] = reported or local
        if provider in manual:
            labels[provider], sources[provider] = manual[provider], "manual"
        elif automatic[provider]:
            labels[provider] = automatic[provider]
            sources[provider] = "provider" if reported else "reference"
        else:
            sources[provider] = "unknown"
    return {"plan_labels": labels, "plan_sources": sources, "automatic_plans": automatic,
            "plan_choices": SUGGESTIONS}


def manual_label(name, cycle):
    if not isinstance(name, str) or not isinstance(cycle, str) or cycle not in CYCLES:
        raise ValueError("请选择套餐名称和周期")
    name = name.strip()
    if not re.fullmatch(r"[\w][\w +./×-]{0,19}", name) or name.casefold().startswith(("sk-", "sk_")):
        raise ValueError("套餐名称请用 1 至 20 个文字、数字或常见套餐符号")
    return name + CYCLES[cycle]


def save_plan(explicit_config_path, provider, mode, name="", cycle=""):
    """The client controls only one display label. No user-supplied file name or arbitrary config patch."""
    if not isinstance(provider, str) or provider not in PROVIDERS or mode not in ("auto", "manual"):
        raise ValueError("请选择支持的服务和识别方式")
    if mode == "auto" and (name or cycle):
        raise ValueError("恢复自动时无需填写套餐")
    label = manual_label(name, cycle) if mode == "manual" else ""
    configured = explicit_config_path or os.environ.get("AI_QUOTA_METER_CONFIG", "").strip()
    path = Path(configured) if configured else default_user_config_path()
    root = Path(__file__).resolve().parents[1]
    if (not path.is_absolute() or path.suffix.lower() != ".json" or path.is_symlink()
            or path.resolve().is_relative_to(root)):
        raise ValueError("请使用仓库外的个人 JSON 配置")
    if not configured and not path.exists() and (root / "config.json").exists():
        raise ValueError("请先将项目配置迁移到用户配置目录")
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("配置文件类型异常，未修改")
    previous = path.read_bytes() if path.exists() else None
    try:
        data = json.loads(previous.decode("utf-8-sig")) if previous is not None else {}
    except (UnicodeError, ValueError) as exc:
        raise ValueError("个人配置无法解析，已保留原文件") from exc
    if not isinstance(data, dict) or not isinstance(data.get("plan_labels", {}), dict):
        raise ValueError("个人配置格式异常，已保留原文件")
    labels = data.get("plan_labels", {})
    if label:
        labels[provider] = label
    elif provider in labels:
        del labels[provider]
    else:
        return
    if labels:
        data["plan_labels"] = labels
    else:
        data.pop("plan_labels", None)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    raw = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".quota-", suffix=".tmp")
    pending = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if (path.read_bytes() if path.exists() else None) != previous:
            raise ValueError("配置已变化，请刷新后重试")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
