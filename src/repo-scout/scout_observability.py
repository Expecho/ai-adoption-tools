"""
Observability and audit measurements, gathered in Python without a model: which logging, telemetry and tracing libraries are used,
how much unstructured logging there is, whether requests and jobs carry a correlation id, which patterns record who changed what,
whether the code around login and impersonation logs anything, how many exceptions are swallowed, whether sensitive data is passed
to log calls, what log level production runs at and what the infrastructure code says about retention, diagnostics and alerts.

The numbers are approximate (regular expressions, not parsers). They tell the observability scout what to read; it judges.
No matched text is reported, only counts and file names.
"""
from __future__ import annotations

import re
from pathlib import Path

import scout_maintainability as sm

LIBRARIES = {
    "Serilog": r"\bSerilog\b", "NLog": r"\bNLog\b", "log4net": r"\blog4net\b", "Microsoft.Extensions.Logging (ILogger)": r"\bILogger(?:<|\b)",
    "Application Insights": r"(?i)applicationinsights", "OpenTelemetry": r"(?i)opentelemetry", "Sentry": r"\bSentry\b|sentry_sdk|@sentry",
    "Datadog": r"Datadog|ddtrace|dd-trace", "Prometheus": r"prometheus[-_]net|prom-client|prometheus_client|UseHttpMetrics",
    "Python logging": r"(?m)^\s*import logging|logging\.getLogger", "structlog": r"\bstructlog\b", "winston, pino or bunyan": r"\b(?:winston|pino|bunyan)\b",
    "slf4j, logback or log4j": r"slf4j|logback|log4j", "Elastic APM": r"Elastic\.Apm|elastic-apm", "Azure Monitor": r"Azure\.Monitor|azure-monitor",
}
LIBRARY_RE = {k: re.compile(v) for k, v in LIBRARIES.items()}
UNSTRUCTURED = {
    "Console.WriteLine or Debug.WriteLine": r"\b(?:Console|Debug)\.Write(?:Line)?\(", "console.log, warn or error": r"\bconsole\.(?:log|warn|error|info|debug)\(",
    "print()": r"(?m)^\s*print\(", "System.out or System.err": r"System\.(?:out|err)\.print", "fmt.Print": r"\bfmt\.Print",
}
UNSTRUCTURED_RE = {k: re.compile(v) for k, v in UNSTRUCTURED.items()}
INTERPOLATED_LOG = re.compile(r"(?:_?[lL]ogger|Log)\.\w*(?:Log|Information|Warning|Error|Debug|Critical|Trace)\w*\(\s*\$\"|logg(?:er|ing)\.\w+\(\s*f[\"']")
CORRELATION = {
    "X-Correlation-Id / X-Request-Id": r"X-Correlation-?Id|X-Request-?Id|x-correlation", "W3C traceparent / Activity": r"traceparent|Activity\.Current|System\.Diagnostics\.Activity",
    "CorrelationId / correlation_id": r"CorrelationId|correlation_id|correlationId", "request_id / trace_id": r"request_id|trace_id|TraceIdentifier",
    "async-local context": r"AsyncLocal|AsyncLocalStorage|contextvars|cls-hooked",
}
CORRELATION_RE = {k: re.compile(v) for k, v in CORRELATION.items()}
HEALTH = re.compile(r"MapHealthChecks|AddHealthChecks|[\"'/]healthz?[\"'/]|[\"'/]readyz[\"'/]|[\"']/metrics[\"']|UseHttpMetrics|livenessProbe|readinessProbe|/health\b")
AUDIT = {
    "created / modified by (who changed it)": r"\b(?:CreatedBy|ModifiedBy|UpdatedBy|LastModifiedBy|created_by|updated_by|modified_by)\b",
    "audit log or trail types": r"\b(?:IAuditable|AuditLog|AuditTrail|AuditEvent|AuditEntry|audit_log|audit_trail|AuditRecord)\b|\[Audit\w*\]",
    "history or temporal tables": r"(?i)\b(?:temporal table|history table|_history\b|SYSTEM_VERSIONING|ChangeFeed|change feed)",
    "soft delete": r"\b(?:SoftDelete|IsDeleted|DeletedAt|deleted_at|is_deleted)\b",
    "event sourcing": r"(?i)event[- ]sourc|\bEventStore\b|\bMarten\b|\bAggregateRoot\b",
}
AUDIT_RE = {k: re.compile(v) for k, v in AUDIT.items()}
AUTH_FILE = re.compile(r"(?i)\b(?:login|signin|sign_in|authenticate|OnAuthenticationFailed|OnTokenValidated|password|jwt)\b")
LOG_CALL = re.compile(r"(?i)\b(?:log|logger|logging|_logger|console|trace|telemetry\w*)\s*\.\s*\w+\(|\bLog(?:Information|Warning|Error|Debug|Critical)\(")
AUDIT_CALL = re.compile(r"(?i)audit")
IMPERSONATE = re.compile(r"(?i)impersonat")
SWALLOWED = {
    "empty catch block": re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*(?://[^\n]*)?\s*\}"),
    "catch that only returns or continues": re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*(?:return[^;\n]*;|continue;|break;)\s*\}"),
    "except: pass (or return or continue)": re.compile(r"except[^:\n]*:\s*\n\s*(?:pass|continue|return[^\n]*)\s*(?:\n|$)"),
    "Catch ... End Try with nothing in it": re.compile(r"(?i)\bCatch\b[^\n]*\n\s*End Try"),
    "On Error Resume Next": re.compile(r"(?i)On Error Resume Next"),
}
GENERIC_CATCH = re.compile(r"catch\s*\(\s*(?:System\.)?Exception\b|catch\s*\{|except\s*:|except\s+(?:Base)?Exception\b|(?i:Catch\s+\w+\s+As\s+(?:System\.)?Exception\b)")
# a real logging call (logger.x(, _log.x(, LogWarning(, console.x(, print(), not a function that merely starts with "log" such as login(...)
LOGGING_CALL = r"(?:\b\w*[lL]og(?:ger|ging)?\s*\.\s*\w+\(|\bLog(?:Information|Warning|Error|Debug|Critical|Trace)\(|\bconsole\.\w+\(|\bprint\(|\bSystem\.out\.print\w*\()"
SENSITIVE_LOG = re.compile(LOGGING_CALL + r"[^\n]{0,160}?\b(?:(?i:password|passwd|secret|token|authorization|apikey|api_key|credit_?card|card_?number|ssn|iban))\b")
PERSONAL_LOG = re.compile(LOGGING_CALL + r"[^\n]{0,160}?\b(?:(?i:email|e-mail|phone|telephone|address|birth\w*|full_?name))\b")
PROD_LEVEL = re.compile(r"(?i)\"(?:Default|MinimumLevel|LogLevel)\"\s*:\s*\"(?:Debug|Trace|Verbose)\"")
RETENTION = re.compile(r"(?i)retention(?:InDays|_in_days|Days)?['\"]?\s*[:=]\s*(\d+)")
IAC_FILE = re.compile(r"(?i)\.(?:bicep|tf|tfvars)$|azuredeploy[^/]*\.json$|(^|/)(?:infra|deploy|iac|terraform|bicep)/[^/]+\.(?:json|ya?ml)$")
ALERT_RULE = re.compile(r"Microsoft\.Insights/(?:metricAlerts|scheduledQueryRules|activityLogAlerts)|azurerm_monitor_(?:metric|scheduled_query_rules|activity_log)_alert|(?m:^\s*-?\s*alert:\s*\S)|CloudWatch::Alarm|aws_cloudwatch_metric_alarm")
DIAGNOSTICS = re.compile(r"Microsoft\.Insights/diagnosticSettings|diagnosticSettings|azurerm_monitor_diagnostic_setting")
WORKSPACE = re.compile(r"Microsoft\.OperationalInsights/workspaces|azurerm_log_analytics_workspace")
IMMUTABILITY = re.compile(r"(?i)immutabilityPolicy|immutableStorageWithVersioning|immutability_policy|object_lock|WORM")


def _prod(files: list[str]) -> list[str]:
    return [f for f in files if Path(f).suffix.lower() in sm.CODE_EXTS and not sm.GENERATED.search(f.replace("\\", "/")) and not sm.TEST_PATH.search(f)]


def _top(counts: dict[str, int], k: int = 6) -> list[dict]:
    return [{"file": f, "count": n} for f, n in sorted(counts.items(), key=lambda kv: -kv[1])[:k]]


def _files_by(rxs: dict[str, re.Pattern], files: list[str], texts: dict[str, str]) -> list[dict]:
    found: dict[str, list[str]] = {}
    for f in files:
        text = texts.get(f)
        if not text:
            continue
        for name, rx in rxs.items():
            if rx.search(text):
                found.setdefault(name, []).append(f)
    return [{"name": k, "files": len(v), "examples": v[:3]} for k, v in sorted(found.items(), key=lambda kv: -len(kv[1]))]


def gather(files: list[str], texts: dict[str, str]) -> dict:
    prod = _prod(files)
    unstructured: dict[str, int] = {}
    unstructured_files: dict[str, int] = {}
    swallowed: dict[str, int] = {}
    swallowed_files: dict[str, int] = {}
    sensitive_files: dict[str, int] = {}
    personal_files: dict[str, int] = {}
    interpolated = generic = 0
    auth_files = auth_logged = imp_files = imp_logged = 0
    for f in prod:
        text = texts.get(f)
        if not text:
            continue
        for name, rx in UNSTRUCTURED_RE.items():
            n = len(rx.findall(text))
            if n:
                unstructured[name] = unstructured.get(name, 0) + n
                unstructured_files[f] = unstructured_files.get(f, 0) + n
        for name, rx in SWALLOWED.items():
            n = len(rx.findall(text))
            if n:
                swallowed[name] = swallowed.get(name, 0) + n
                swallowed_files[f] = swallowed_files.get(f, 0) + n
        interpolated += len(INTERPOLATED_LOG.findall(text))
        generic += len(GENERIC_CATCH.findall(text))
        s, p = len(SENSITIVE_LOG.findall(text)), len(PERSONAL_LOG.findall(text))
        if s:
            sensitive_files[f] = s
        if p:
            personal_files[f] = p
        if AUTH_FILE.search(text):
            auth_files += 1
            auth_logged += bool(LOG_CALL.search(text))
        if IMPERSONATE.search(text):
            imp_files += 1
            imp_logged += bool(LOG_CALL.search(text) or AUDIT_CALL.search(text))
    iac = [f for f in files if IAC_FILE.search(f.replace("\\", "/"))]
    iac_text = {f: texts.get(f) or "" for f in iac}
    retention = sorted({int(m) for t in iac_text.values() for m in RETENTION.findall(t)})
    prod_config = [f for f in files if re.search(r"(?i)(production|prod)[^/]*\.(?:json|ya?ml)$", f) and (texts.get(f) and PROD_LEVEL.search(texts[f]))]
    return {
        "note": "approximate counts and file names, never the matched text; use them to decide what to read",
        "production_files_scanned": len(prod),
        "logging_libraries": _files_by(LIBRARY_RE, files, texts),
        "unstructured_logging": {"total": sum(unstructured.values()), "by_kind": unstructured, "top_files": _top(unstructured_files)},
        "interpolated_log_messages": interpolated,
        "correlation_markers": _files_by(CORRELATION_RE, prod, texts),
        "health_and_metrics_files": [f for f in prod + [x for x in files if re.search(r"(?i)(deployment|values)[^/]*\.ya?ml$", x)] if texts.get(f) and HEALTH.search(texts[f])][:8],
        "audit_patterns": _files_by(AUDIT_RE, files, texts),
        "security_event_logging": {"auth_related_files": auth_files, "of_which_with_a_logging_call": auth_logged,
                                   "impersonation_files": imp_files, "impersonation_files_with_logging_or_audit": imp_logged},
        "swallowed_exceptions": {"total": sum(swallowed.values()), "by_kind": swallowed, "top_files": _top(swallowed_files)},
        "generic_catch_handlers": generic,
        "sensitive_data_in_log_calls_possible": {"total": sum(sensitive_files.values()), "top_files": _top(sensitive_files)},
        "personal_data_in_log_calls_possible": {"total": sum(personal_files.values()), "top_files": _top(personal_files)},
        "debug_or_trace_level_in_production_config": prod_config[:6],
        "infrastructure": {"iac_files": len(iac), "retention_values_in_days": retention[:8],
                           "diagnostic_settings": any(DIAGNOSTICS.search(t) for t in iac_text.values()),
                           "log_workspaces": sum(len(WORKSPACE.findall(t)) for t in iac_text.values()),
                           "alert_rules": sum(len(ALERT_RULE.findall(texts.get(f) or "")) for f in files if IAC_FILE.search(f.replace("\\", "/")) or re.search(r"(?i)(alerts?|rules)[^/]*\.ya?ml$", f)),
                           "immutability_settings": any(IMMUTABILITY.search(t) for t in iac_text.values())},
    }
