"""
Conservative compiler scaffold.

The hackathon's rule language is defined in Night_Watch_Rule_Language.pdf.
This module deliberately does not guess at unsupported English phrasing.
It accepts already-compiled rules for local development and returns a
COMPILATION_FAILED-compatible exception for unimplemented natural language.
"""


class RuleCompilationError(ValueError):
    pass


def compile_ruleset(source):
    if not isinstance(source, dict):
        raise RuleCompilationError("Ruleset must be an object")

    # Allow precompiled rules for tests and development.
    if "compiled_rules" in source:
        return {
            "version": source.get("version"),
            "default": source.get("default", {"decision": "APPROVE", "reason_codes": ["NONE"]}),
            "compiled_rules": source["compiled_rules"],
        }

    rules = source.get("rules", [])
    if not isinstance(rules, list):
        raise RuleCompilationError("rules must be a list")

    if not rules:
        return {
            "version": source.get("version"),
            "default": source.get("default", {"decision": "APPROVE", "reason_codes": ["NONE"]}),
            "compiled_rules": [],
        }

    # Natural-language translation must be implemented against the
    # supplied Rule Language document before this can pass the grader.
    raise RuleCompilationError(
        "Natural-language rule compilation is not implemented yet"
    )
