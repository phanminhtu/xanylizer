"""Bounded, local-only Codex session token audit."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


TOKEN_FIELDS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)
DISPLAY_FIELDS = {
    "input_tokens": "input",
    "cached_input_tokens": "cached_input",
    "cache_write_input_tokens": "cache_write_input",
    "output_tokens": "output",
    "reasoning_output_tokens": "reasoning_output",
    "total_tokens": "total",
}
SENSITIVE_NAMES = ("auth", "password", "secret", "token", "cookie", "sid", ".env")
TOOL_ITEM_TYPES = {"CommandExecution", "FileChange", "Extension"}
CAUSE_CATEGORIES = ("file_read", "search_or_inventory", "git_output", "json_processing", "unknown")
TRUNCATION_SIZE = 65536
MAX_DETAIL_EVENTS = 1000


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()


def session_files(home: Path | None = None) -> list[Path]:
    root = (home or codex_home()) / "sessions"
    if not root.is_dir():
        return []
    return sorted(root.rglob("*.jsonl"), key=lambda path: path.stat().st_mtime)


def resolve_selector(selector: str, files: list[Path]) -> list[Path]:
    if selector == "latest":
        return files[-1:] if files else []
    candidate = Path(selector).expanduser()
    if candidate.is_file():
        return [candidate]
    matches = [path for path in files if selector in path.name or selector in str(path)]
    return matches[-1:] if matches else []


def resolve_selection(selector: str | None, days: int | None, files: list[Path]) -> list[Path]:
    if selector:
        return resolve_selector(selector, files)
    if days is not None:
        cutoff = datetime.now(timezone.utc).timestamp() - days * 86400
        return [path for path in files if path.stat().st_mtime >= cutoff]
    return files[-1:] if files else []


def number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def add_usage(totals: dict[str, int], usage: dict[str, Any], observed: set[str]) -> bool:
    values = {field: number(usage.get(field)) for field in TOKEN_FIELDS}
    if values["total_tokens"] is None and not any(value is not None for value in values.values()):
        return False
    for field, value in values.items():
        if value is not None:
            totals[field] += value
            observed.add(field)
    return True


def add_cumulative_delta(totals: dict[str, int], current: dict[str, Any], previous: dict[str, int], observed: set[str]) -> bool:
    values = {field: number(current.get(field)) for field in TOKEN_FIELDS}
    if not any(value is not None for value in values.values()):
        return False
    for field, value in values.items():
        if value is None:
            continue
        delta = max(0, value - previous.get(field, 0))
        totals[field] += delta
        previous[field] = value
        observed.add(field)
    return True


def safe_executable(command: str) -> str:
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    if not isinstance(command, str):
        return "unknown"
    match = re.search(r"(?:^|[\\/])([A-Za-z0-9_.-]+?)(?:\.exe)?(?:\s|$)", command.strip())
    if not match:
        return "unknown"
    return match.group(1).lower()


def utf8_size(value: Any) -> int:
    return len(value.encode("utf-8", errors="replace")) if isinstance(value, str) else 0


def command_fingerprint(command: Any) -> str:
    if isinstance(command, list):
        text = " ".join(str(part) for part in command)
    else:
        text = str(command or "")
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def path_fingerprint(path: Path) -> str:
    return hashlib.sha256(str(path).encode("utf-8", errors="replace")).hexdigest()[:16]


def sensitive_path(path: Path) -> bool:
    lowered = str(path).lower()
    return any(name in lowered for name in SENSITIVE_NAMES)


def output_category(command: Any) -> str:
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    if not isinstance(command, str):
        return "unknown"
    # Classify only command syntax. Never include command text in the report.
    if re.search(r"\b(?:get-content|cat|type|gc)\b", command, re.I):
        return "file_read"
    if re.search(r"\b(?:rg|ripgrep|grep|get-childitem|gci|find|ls|dir)\b", command, re.I):
        return "search_or_inventory"
    if re.search(r"\b(?:convertfrom-json|convertto-json|jq)\b", command, re.I):
        return "json_processing"
    if re.search(r"\bgit\s+(?:diff|show|log)\b", command, re.I):
        return "git_output"
    return "unknown"


def command_paths(command: str, cwd: str | None) -> Iterable[Path]:
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    if not isinstance(command, str):
        return []
    candidates = re.findall(r"['\"]([^'\"]+)['\"]|([A-Za-z]:\\[^\s'\"]+|(?:\.\.?[\\/])[^\s'\"]+)", command)
    result: list[Path] = []
    base = Path(cwd) if cwd else Path.cwd()
    for quoted, bare in candidates:
        raw = quoted or bare
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = base / path
        try:
            if path.is_file() and not sensitive_path(path):
                result.append(path.resolve())
        except OSError:
            continue
    return result


def read_jsonl(path: Path, detail: bool) -> dict[str, Any]:
    totals = {field: 0 for field in TOKEN_FIELDS}
    tool_types: Counter[str] = Counter()
    declared_tools: Counter[str] = Counter()
    tool_bytes: Counter[str] = Counter()
    tool_events: list[dict[str, Any]] = []
    actual_tool_types: Counter[str] = Counter()
    repeated_files: Counter[str] = Counter()
    commands: Counter[tuple[str, str]] = Counter()
    command_records: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    command_status: Counter[str] = Counter()
    category_events: Counter[str] = Counter()
    category_bytes: Counter[str] = Counter()
    event_evidence: list[dict[str, Any]] = []
    observed: set[str] = set()
    cumulative_by_thread: dict[str, dict[str, int]] = defaultdict(dict)
    usage_records = 0
    missing_usage = 0
    line_count = 0
    try:
        handle = path.open("r", encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"path": str(path), "error": str(exc), "usage_records": 0, "lines": 0}
    with handle:
        for line_number, line in enumerate(handle, 1):
            line_count += 1
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            payload = event.get("payload") if isinstance(event, dict) else None
            if not isinstance(payload, dict):
                continue
            if event.get("type") == "response_item":
                for declared in payload.get("tools", []):
                    if isinstance(declared, dict) and isinstance(declared.get("name"), str):
                        declared_tools[declared["name"]] += 1
            if event.get("type") == "token_usage_record":
                usage = payload.get("usage")
                used = add_usage(totals, usage, observed) if isinstance(usage, dict) else False
                if not used:
                    cumulative = payload.get("turn_token_usage") or payload.get("thread_token_usage")
                    if isinstance(cumulative, dict):
                        thread = str(payload.get("thread_id") or event.get("thread_id") or "default")
                        used = add_cumulative_delta(totals, cumulative, cumulative_by_thread[thread], observed)
                if used:
                    usage_records += 1
                else:
                    missing_usage += 1
            if event.get("type") != "event_msg" or payload.get("type") != "item_completed":
                continue
            item = payload.get("item")
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if item_type not in TOOL_ITEM_TYPES:
                continue
            tool_types[item_type] += 1
            actual_tool_types[item_type] += 1
            output = item.get("aggregated_output")
            output_bytes = utf8_size(output)
            if not output_bytes:
                output_bytes = utf8_size(item.get("stdout")) + utf8_size(item.get("stderr"))
            label = safe_executable(item.get("command", "")) if item_type == "CommandExecution" else str(item_type)
            category = output_category(item.get("command")) if item_type == "CommandExecution" else "unknown"
            category_events[category] += 1
            category_bytes[category] += output_bytes
            tool_bytes[label] += output_bytes
            if item_type == "CommandExecution":
                fingerprint = command_fingerprint(item.get("command", ""))
                commands[(label, fingerprint)] += 1
                status = str(item.get("status") or "unknown").lower()
                command_status[status] += 1
                command_records[(label, fingerprint)].append({"line": line_number, "status": status})
            else:
                fingerprint = None
            event_info = {
                "line": line_number,
                "type": item_type,
                "tool": label,
                "output_bytes": output_bytes,
                "category": category,
                "fingerprint": fingerprint,
                "possible_truncation": output_bytes == TRUNCATION_SIZE,
            }
            if detail and len(tool_events) < MAX_DETAIL_EVENTS:
                tool_events.append(event_info)
            if len(event_evidence) < MAX_DETAIL_EVENTS:
                event_evidence.append(event_info)
            for read_path in command_paths(item.get("command", ""), item.get("cwd")):
                repeated_files[path_fingerprint(read_path)] += 1
    return {
        "path": str(path),
        "lines": line_count,
        "usage_records": usage_records,
        "missing_usage": missing_usage,
        "tool_types": dict(tool_types),
        "actual_tool_types": dict(actual_tool_types),
        "declared_tools": dict(declared_tools),
        "tool_bytes": dict(tool_bytes),
        "tool_events": tool_events,
        "file_reads": dict(repeated_files),
        "commands": [{"tool": tool, "fingerprint": fingerprint, "occurrences": count}
                     for (tool, fingerprint), count in commands.items()],
        "command_records": [{"tool": tool, "fingerprint": fingerprint, "events": records}
                            for (tool, fingerprint), records in command_records.items()],
        "command_status": dict(command_status),
        "category_events": dict(category_events),
        "category_bytes": dict(category_bytes),
        "event_evidence": event_evidence,
        "observed_fields": sorted(observed),
        "raw_totals": totals,
    }


def find_instruction_files(files: list[Path], home: Path) -> tuple[list[Path], list[Path]]:
    roots = {home, Path.cwd()}
    for path in files:
        try:
            roots.add(path.parent)
        except OSError:
            pass
    agents: set[Path] = set()
    skills: set[Path] = set()
    for root in roots:
        current = root
        for _ in range(6):
            candidate = current / "AGENTS.md"
            if candidate.is_file():
                agents.add(candidate)
            for skill_root in (current / ".agents" / "skills", current / ".codex" / "skills"):
                if skill_root.is_dir():
                    skills.update(skill_root.rglob("SKILL.md"))
            if current.parent == current:
                break
            current = current.parent
    return sorted(agents), sorted(skills)


def duplicate_instruction_lines(paths: list[Path]) -> list[dict[str, Any]]:
    occurrences: dict[str, list[str]] = defaultdict(list)
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            normalized = " ".join(line.split())
            if len(normalized) >= 40 and not normalized.startswith("#"):
                occurrences[normalized].append(str(path))
    result = []
    for line, owners in occurrences.items():
        unique = sorted(set(owners))
        if len(unique) > 1:
            result.append({"shared_files": unique, "chars": len(line)})
    return sorted(result, key=lambda item: (-len(item["shared_files"]), -item["chars"]))[:20]


def mcp_config(home: Path) -> dict[str, Any]:
    config = home / "config.toml"
    servers: dict[str, bool | None] = {}
    current: str | None = None
    try:
        lines = config.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"config": str(config), "servers": {}, "unknown": True}
    for line in lines:
        match = re.match(r"\[mcp_servers\.([^]]+)\]", line.strip())
        if match:
            current = match.group(1)
            servers[current] = None
        elif current and re.match(r"enabled\s*=", line.strip()):
            value = line.split("=", 1)[1].strip().lower()
            servers[current] = value == "true" if value in ("true", "false") else None
    return {
        "config": str(config),
        "servers": {name: value for name, value in servers.items()},
        "unknown": False,
    }


def audit(files: list[Path], detail: bool = False) -> dict[str, Any]:
    totals = {field: 0 for field in TOKEN_FIELDS}
    usage_records = 0
    missing_usage = 0
    tool_types: Counter[str] = Counter()
    tool_bytes: Counter[str] = Counter()
    actual_tool_types: Counter[str] = Counter()
    declared_tools: Counter[str] = Counter()
    file_reads: Counter[str] = Counter()
    observed_fields: set[str] = set()
    evidence: list[dict[str, Any]] = []
    session_stats: list[dict[str, Any]] = []
    repeated_commands: Counter[tuple[str, str]] = Counter()
    command_status: Counter[str] = Counter()
    command_records: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    all_event_evidence: list[dict[str, Any]] = []
    cause_event_counts: Counter[str] = Counter()
    cause_byte_counts: Counter[str] = Counter()
    for path in files:
        item = read_jsonl(path, detail)
        usage_records += item.get("usage_records", 0)
        missing_usage += item.get("missing_usage", 0)
        tool_types.update(item.get("tool_types", {}))
        actual_tool_types.update(item.get("actual_tool_types", {}))
        declared_tools.update(item.get("declared_tools", {}))
        tool_bytes.update(item.get("tool_bytes", {}))
        file_reads.update(item.get("file_reads", {}))
        observed_fields.update(item.get("observed_fields", []))
        raw_totals = item.get("raw_totals", {})
        for field, value in raw_totals.items():
            totals[field] += value
        for command in item.get("commands", []):
            key = (command["tool"], command["fingerprint"])
            repeated_commands[key] += command["occurrences"]
        for command in item.get("command_records", []):
            command_records[(command["tool"], command["fingerprint"])].extend(command["events"])
        command_status.update(item.get("command_status", {}))
        cause_event_counts.update(item.get("category_events", {}))
        cause_byte_counts.update(item.get("category_bytes", {}))
        for event in item.get("event_evidence", []):
            if len(all_event_evidence) < MAX_DETAIL_EVENTS:
                all_event_evidence.append({"session": Path(item.get("path", "")).name, **event})
        session_tokens = {DISPLAY_FIELDS[field]: (raw_totals[field] if field in item.get("observed_fields", []) else None)
                          for field in TOKEN_FIELDS}
        if isinstance(session_tokens.get("input"), int) and isinstance(session_tokens.get("cached_input"), int):
            session_tokens["uncached_input"] = session_tokens["input"] - session_tokens["cached_input"]
        else:
            session_tokens["uncached_input"] = None
        session_stats.append({
            "session": Path(item.get("path", "")).name,
            "model_calls": item.get("usage_records", 0),
            "tokens": session_tokens,
            "tool_calls": sum(item.get("tool_types", {}).values()),
            "command_status": item.get("command_status", {}),
            "largest_tools": [{"tool": name, "output_bytes": value}
                              for name, value in Counter(item.get("tool_bytes", {})).most_common(3)],
        })
        if detail:
            evidence.append({"session": Path(item.get("path", "")).name,
                             "lines": item.get("lines", 0),
                             "tool_events": item.get("tool_events", [])})
    result: dict[str, Any] = {
        "sessions": [path.name for path in files],
        "session_count": len(files),
        "model_calls": usage_records,
        "usage_records_missing_tokens": missing_usage,
        "tokens": {DISPLAY_FIELDS[field]: (value if field in observed_fields else None) for field, value in totals.items()},
        "tool_calls": sum(tool_types.values()),
        "tool_types": dict(tool_types),
        "actual_tool_event_types": dict(actual_tool_types),
        "declared_tool_names": dict(declared_tools),
        "tool_output_bytes": sum(tool_bytes.values()),
        "largest_tools": [{"tool": name, "output_bytes": value} for name, value in tool_bytes.most_common(5)],
        "repeated_files": [{"fingerprint": name, "mentions": count} for name, count in file_reads.most_common(20) if count > 1],
        "session_stats": session_stats,
        "command_status": dict(command_status),
        "repeated_commands": [{"tool": tool, "fingerprint": fingerprint, "occurrences": count,
                               "possible_retries": count - 1,
                               "evidence": command_records[(tool, fingerprint)][:10]}
                              for (tool, fingerprint), count in repeated_commands.most_common(20) if count > 1],
        "token_basis": {
            "tokens": "payload.usage fields or deltas of cumulative usage fields",
            "uncached_input": "derived as input minus cached_input",
            "tool_output": "UTF-8 byte count; not tokens",
        },
        "unknown": [],
    }
    result["cause_totals"] = {category: {"events": cause_event_counts.get(category, 0),
                                         "bytes": cause_byte_counts.get(category, 0)}
                              for category in CAUSE_CATEGORIES}
    result["possible_truncation_events"] = [event for event in all_event_evidence
                                             if event.get("possible_truncation")]
    if not files:
        result["unknown"].append("No matching session logs")
    if not usage_records:
        result["unknown"].append("Token usage fields unavailable")
    for field in TOKEN_FIELDS:
        if field not in observed_fields:
            result["unknown"].append(f"Missing token field: {DISPLAY_FIELDS[field]}")
    if isinstance(result["tokens"].get("input"), int) and isinstance(result["tokens"].get("cached_input"), int):
        result["tokens"]["uncached_input"] = result["tokens"]["input"] - result["tokens"]["cached_input"]
    else:
        result["tokens"]["uncached_input"] = None
        result["unknown"].append("Uncached input unavailable")
    if detail:
        result["evidence"] = evidence
        result["largest_events"] = sorted(
            ({"session": item["session"], **event} for item in evidence for event in item["tool_events"]),
            key=lambda event: event["output_bytes"], reverse=True
        )[:10]
    result["cause_evidence"] = all_event_evidence
    result["causes"] = cause_summary(result)
    result["recommendations"] = recommendations(result)
    return result


def metric_delta(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    fields = ("model_calls", "tool_calls", "tool_output_bytes")
    result = {}
    for field in fields:
        left = previous.get(field)
        right = current.get(field)
        result[field] = right - left if isinstance(left, int) and isinstance(right, int) else None
    for field in ("input", "cached_input", "uncached_input", "cache_write_input", "output", "reasoning_output", "total"):
        left = previous.get("tokens", {}).get(field)
        right = current.get("tokens", {}).get(field)
        result[field] = right - left if isinstance(left, int) and isinstance(right, int) else None
    return result


def cause_summary(result: dict[str, Any]) -> list[dict[str, Any]]:
    causes = []
    for category in CAUSE_CATEGORIES:
        events = [item for item in result.get("cause_evidence", []) if item.get("category") == category]
        totals = result.get("cause_totals", {}).get(category, {})
        if totals.get("events", 0) or totals.get("bytes", 0):
            causes.append({"cause": category, "events": totals.get("events", 0),
                           "bytes": totals.get("bytes", 0),
                           "evidence": events[:10]})
    causes.sort(key=lambda item: (-item["bytes"], -item["events"], item["cause"]))
    for rank, cause in enumerate(causes, 1):
        cause["rank"] = rank
    return causes


def recommendations(result: dict[str, Any]) -> list[dict[str, Any]]:
    advice = {
        "file_read": "Đọc đúng method hoặc khoảng dòng; ưu tiên StarAnalyzer context/query khi phù hợp.",
        "search_or_inventory": "Giới hạn phạm vi và số kết quả; ưu tiên StarAnalyzer query/context khi phù hợp.",
        "json_processing": "Chọn field cần thiết thay vì xử lý toàn bộ JSON lớn.",
        "git_output": "Dùng git --stat hoặc giới hạn diff/show/log vào phần cần kiểm tra.",
    }
    result_items = [{"rank": cause["rank"], "cause": cause["cause"],
                     "evidence_events": cause["events"], "evidence_bytes": cause["bytes"],
                     "recommendation": advice[cause["cause"]]}
                    for cause in result.get("causes", [])[:3] if cause["cause"] in advice]
    failed = result.get("command_status", {}).get("failed", 0)
    if failed and any(item.get("possible_retries", 0) for item in result.get("repeated_commands", [])):
        result_items.append({"cause": "command_failure_retry", "evidence_events": failed,
                             "evidence_bytes": 0,
                             "recommendation": "Kiểm tra nguyên nhân command lỗi trước khi retry."})
    return result_items


def short_report(result: dict[str, Any], include_causes: bool = True,
                 include_recommendations: bool = False) -> str:
    tokens = result["tokens"]
    def display(field: str) -> str:
        value = tokens.get(field)
        return str(value) if isinstance(value, int) else "unknown"
    lines = [
        "Codex Token Audit",
        f"Sessions: {result['session_count']} | model calls: {result['model_calls']} | tool calls: {result['tool_calls']}",
        f"Input: {display('input')} | cached: {display('cached_input')} | uncached: {display('uncached_input')} | output: {display('output')} | reasoning: {display('reasoning_output')} | total: {display('total')}",
        f"Commands: success={result['command_status'].get('completed', 0)} | failed={result['command_status'].get('failed', 0)} | possible retries={sum(item['possible_retries'] for item in result['repeated_commands'])}",
        f"Highest tool output total: {(result['largest_tools'][0]['tool'] + ' ' + str(result['largest_tools'][0]['output_bytes']) + ' bytes') if result['largest_tools'] else 'unknown'}",
    ]
    for event in result.get("largest_events", []):
        lines.append(f"Event: {event['tool']} {event['output_bytes']} bytes | {event['category']} | {event['session']}:{event['line']} | possible_truncation={event['possible_truncation']}")
    if include_causes:
        lines.extend(["", "Cause                Events    Bytes"])
        for cause in result.get("causes", [])[:3]:
            lines.append(f"{cause['cause']:<20}{cause['events']:>6} {cause['bytes']:>9}")
    if include_recommendations and result.get("recommendations"):
        lines.extend(["", "Recommendations:"])
        for item in result["recommendations"][:3]:
            lines.append(f"- {item['cause']}: {item['recommendation']}")
    if result["unknown"]:
        lines.append("Unknown: " + "; ".join(result["unknown"]))
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit local Codex session token usage.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--session", help="latest, session id, or JSONL path")
    group.add_argument("--days", type=int, metavar="N", help="include logs modified in the last N days")
    parser.add_argument("--compare", nargs=2, metavar=("PREVIOUS", "CURRENT"), help="compare two session selectors")
    parser.add_argument("--detail", action="store_true", help="include bounded evidence")
    parser.add_argument("--causes", action="store_true", help="show ranked byte-based causes")
    parser.add_argument("--recommend", action="store_true", help="show evidence-based recommendations")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument("--format", choices=("text", "json"), help="output format")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv or sys.argv[1:])
    files = session_files()
    if args.compare:
        previous_files = resolve_selection(args.compare[0], None, files)
        current_files = resolve_selection(args.compare[1], None, files)
        previous = audit(previous_files, args.detail)
        current = audit(current_files, args.detail)
        output: Any = {"previous": previous, "current": current, "delta": metric_delta(previous, current)}
        text = json.dumps(output, ensure_ascii=False, indent=2) if args.json or args.format == "json" else short_report(current) + "\nDelta: " + json.dumps(output["delta"], ensure_ascii=False)
    else:
        selected = resolve_selection(args.session, args.days, files)
        output = audit(selected, args.detail)
        show_causes = args.causes or not (args.causes or args.recommend)
        show_recommendations = args.recommend or not (args.causes or args.recommend)
        text = json.dumps(output, ensure_ascii=False, indent=2) if args.json or args.format == "json" else short_report(output, show_causes, show_recommendations)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
