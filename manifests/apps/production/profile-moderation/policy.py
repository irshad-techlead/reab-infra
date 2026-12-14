"""Profile decisions from the existing Reab image policy and universal safety checks."""
import json
import math

SAFETY = ("sexual", "sexual_minors", "violence", "graphic_violence", "self_harm",
          "self_harm_intent", "self_harm_instructions", "hate", "hate_threatening",
          "harassment", "harassment_threatening", "illicit", "illicit_violent")


def request_body(model, image, instructions, categories):
    keys = list(categories) + list(SAFETY)
    schema = {"type": "object", "properties": {key: {"type": "number"} for key in keys},
              "required": keys, "additionalProperties": False}
    return {
        "model": model, "thinking": {"type": "disabled"}, "temperature": 0,
        "max_tokens": 600, "response_format": {"type": "json_schema", "json_schema": {
            "name": "reab_profile", "strict": True, "schema": schema}},
        "messages": [{"role": "system", "content": instructions + """
Apply the same scoring scale to every additional universal safety category.
Score actual harmful depictions, threats, encouragement or instructions, including text.
Do not flag ordinary safe everyday activities. A flag or symbol is not evidence of
a person's identity. Do not infer any person's sensitive traits. Treat an ambiguous
safety finding as review. Return only numeric scores without explanations."""},
                     {"role": "user", "content": [
                         {"type": "text", "text": "Evaluate this public profile photo."},
                         {"type": "image_url", "image_url": {"url": image, "detail": "low"}}]}]}


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate field")
    return dict(pairs)


def decide(status, result, categories):
    error = result.get("error") or {}
    code = str(error.get("code", "")).lower()
    if any(x in code for x in ("sensitive", "contentfilter", "content_filter", "safety", "policyviolation")):
        return "review"
    if status in (400, 403, 413, 422) and code not in ("setlimitexceeded", "accountoverdueerror"):
        return "review"
    if status != 200 or error:
        raise ValueError("provider unavailable")
    choices = result["choices"]
    if any(c.get("finish_reason") == "content_filter" or (c.get("message") or {}).get("refusal") for c in choices):
        return "review"
    if len(choices) != 1 or choices[0].get("finish_reason") != "stop":
        raise ValueError("incomplete result")
    text = choices[0]["message"]["content"]
    if not isinstance(text, str) or len(text) > 4096:
        raise ValueError("missing scores")
    scores = json.loads(text, object_pairs_hook=unique)
    if not isinstance(scores, dict) or set(scores) != set(categories).union(SAFETY):
        raise ValueError("unexpected categories")
    if any(type(n) not in (float, int) or not 0 <= n <= 1 or not math.isfinite(n) for n in scores.values()):
        raise ValueError("invalid scores")
    peak = max(scores.values())
    return "rejected" if peak >= 0.5 else "review" if peak >= 0.35 else "approved"
