# node: common.skills
"""Shared skill-prompt loader (mirrors story_studio.ai.claude_seam's load_skill/fill).

Insights and the Content Orchestrator keep their agent prompts as committed `.md`
files (a skills/ dir next to the code). This is the one place that reads one and
fills its placeholders — by literal replacement, so braces/code fences in a prompt
never break it (str.format would).

    from skills import load_skill, fill
    tmpl = load_skill("deconstruct", my_skills_dir)
    prompt = fill(tmpl, account="shetalkswork", posts=json_blob)
"""
import os


def load_skill(name, skills_dir):
    """The saved prompt text for `skills_dir/<name>.md`, or '' if missing."""
    try:
        with open(os.path.join(skills_dir, name + ".md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def fill(template, **kw):
    """Insert values into a prompt by literal placeholder replacement
    ({key} -> value). None renders as ''."""
    out = template
    for k, v in kw.items():
        out = out.replace("{" + k + "}", str(v) if v is not None else "")
    return out


if __name__ == "__main__":
    import tempfile
    assert fill("a {x} b {y}", x="Z", y=None) == "a Z b "
    assert fill("no {x} fmt {{braces}} kept", x="1") == "no 1 fmt {{braces}} kept"
    d = tempfile.mkdtemp()
    open(os.path.join(d, "s.md"), "w").write("hi {n}")
    assert load_skill("s", d) == "hi {n}"
    assert load_skill("missing", d) == ""
    print("common.skills self-check OK")
