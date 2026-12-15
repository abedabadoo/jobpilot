"""Optional, editable cover letter PDF for a checked ResumeForge resume."""

from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


def _junction(path: Path) -> bool:
    return getattr(path, "is_junction", lambda: False)()


def role_folder(company: str, title: str) -> Path:
    def safe(value: str) -> str:
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", value).strip(" .")[:90] or "Role"

    root = Path.home() / "Downloads" / "JobPilot RF Docs"
    folder = root / f"{safe(company)} - {safe(title)}"
    if (root.is_symlink() or _junction(root) or folder.is_symlink() or _junction(folder)
            or not folder.resolve().is_relative_to(root.resolve())):
        raise ValueError("The ResumeForge document folder is redirected.")
    return folder


def posting_subfolder(folder: Path, name: str) -> Path:
    posting = folder / name
    if not (re.fullmatch(r"job-[1-9][0-9]*-[0-9a-f]{12}|role-[0-9a-f]{24}", name)
            and not posting.is_symlink() and not _junction(posting)
            and posting.resolve().is_relative_to(folder.resolve())):
        raise ValueError("The ResumeForge posting document folder is redirected.")
    return posting


def workspace_role_folder(company: str, title: str, workspace: Path, posting: str = "") -> Path:
    folder = role_folder(company, title)
    name = Path(workspace).name
    if not re.fullmatch(r"job-[1-9][0-9]*-[0-9a-f]{12}", name):
        role = "\n".join((str(workspace.resolve()), company.strip(), title.strip(), " ".join(posting.split())))
        name = "role-" + hashlib.sha256(role.encode()).hexdigest()[:24]
    return posting_subfolder(folder, name)


def draft_text(profile, company: str, title: str, keywords: str = "") -> str:
    role = profile.roles[0]
    achievements = [bullet.text.rstrip(".") + "." for bullet in role.bullets[:2]]
    priorities = [term.strip() for term in re.split(r"[,;\n]", keywords) if term.strip()][:4]
    focus = ", ".join(priorities)
    return "\n\n".join(
        [
            f"{date.today().strftime('%B %d, %Y').replace(' 0', ' ')}\nHiring Team\n{company}",
            f"Dear Hiring Team,\n\nI am applying for the {title} role at {company}. "
            f"My experience as a {role.title} at {role.company} has prepared me to contribute to this work.",
            " ".join(achievements),
            (f"I am especially interested in the role's focus on {focus}. " if focus else "")
            + "I would welcome the opportunity to discuss how my experience fits your team's needs.",
            f"Sincerely,\n{profile.name}",
        ]
    )


def export_pdf(text: str, profile, destination: Path) -> None:
    if destination.suffix.lower() != ".pdf":
        raise ValueError("Cover letters must be saved as PDF files.")
    font_path = Path(__file__).with_name("fonts") / "LiberationSans-Regular.ttf"
    pdfmetrics.registerFont(TTFont("RF-Cover", str(font_path)))
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = destination.with_name("." + destination.name)
    page = canvas.Canvas(str(stage), pagesize=(612, 792))
    page.setTitle(f"{profile.name} - Cover Letter")
    page.setFillColor(colors.HexColor("#172c2a"))
    page.setFont("RF-Cover", 16)
    page.drawString(48, 740, profile.name)
    page.setFont("RF-Cover", 9)
    page.drawString(48, 721, profile.contact[:110])
    page.setStrokeColor(colors.HexColor("#bdd1ca"))
    page.line(48, 711, 564, 711)
    y = 684
    page.setFillColor(colors.black)
    page.setFont("RF-Cover", 10.5)
    for block in text.strip().split("\n\n"):
        for line in block.splitlines():
            for wrapped in simpleSplit(line, "RF-Cover", 10.5, 516):
                if y < 64:
                    stage.unlink(missing_ok=True)
                    raise ValueError("The cover letter is too long for one page. Shorten it and try again.")
                page.drawString(48, y, wrapped)
                y -= 15
        y -= 13
    page.save()
    stage.replace(destination)

def quick_draft_text(profile, company: str, title: str, job_description: str = "",
                     keywords: str = "", availability: str = "", *, selected=None) -> str:
    """A concise letter using the checked resume's original source sentences.

    Availability is an explicit applicant preference, never inferred from the
    posting. Pass selected.json candidates to match an accompanying resume.
    """
    from .quick_workflow import check_candidates, concise_selection, prepare_quick, _priority_rows
    if not company.strip() or not title.strip():
        raise ValueError("Confirm the company and position before drafting a cover letter.")
    terms = [term.strip() for term in re.split(r"[,;\n]", keywords) if term.strip()]
    plan, rows = prepare_quick(profile, job_description, terms, reviewed_priorities=terms or None)
    candidates = list(selected) if selected is not None else concise_selection(profile, plan, rows)
    issues = check_candidates(profile, candidates)
    if issues:
        raise ValueError("Cover letter source evidence check failed: " + " ".join(issues))
    actionable = _priority_rows(rows, terms or None)
    from .quick_workflow import _ACTION, _score
    candidates.sort(key=lambda c: (-_score(c.text, c.evidence_ids[0], actionable), len(c.text.split())))
    evidence = []
    for candidate in candidates:
        role = next(role for role in profile.roles if role.id == candidate.role_id)
        if _ACTION.match(candidate.text) or re.match(r"^(?:Led|Drove|Ran|Deployed|Automated|Operationalized|Reduced)\b", candidate.text):
            action = candidate.text[0].lower() + candidate.text[1:]
            sentence = f"At {role.company}, I {action}"
        else:
            sentence = f"My work at {role.company} included the following: {candidate.text}"
        if len(" ".join(evidence + [sentence]).split()) <= 85:
            evidence.append(sentence)
        if len(evidence) == 2:
            break
    blocks = [
        f"{date.today().strftime('%B %d, %Y').replace(' 0', ' ')}\nHiring Team\n{company.strip()}",
        f"Dear Hiring Team,\n\nI am applying for the {title.strip()} position at {company.strip()}.",
    ]
    if actionable:
        focus = [row["term"].lower() for row in actionable[:2]]
        blocks.append("The role combines " + " with ".join(focus) + ". "
                      "I would bring an organized approach to learning your procedures and supporting the team.")
    if evidence:
        blocks.append(" ".join(evidence))
    if availability.strip():
        blocks.append("My availability: " + availability.strip())
    blocks.extend(["I would welcome the opportunity to discuss how this experience could help your team. Thank you for considering my application.",
                   f"Sincerely,\n{profile.name}"])
    return "\n\n".join(blocks)
