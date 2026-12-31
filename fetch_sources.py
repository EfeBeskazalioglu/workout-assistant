"""Download the papers the coach may quote and write them to sources/: python fetch_sources.py

Only CC BY papers: the licence is read from the paper itself and anything else stops the script.
Text is left out (see CHANGES) but never reworded."""
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{}/fullTextXML"
SOURCES = Path(__file__).parent / "sources"
PAPERS = {
    "bernardez-vazquez-2022": "PMC9302196",  # hypertrophy: all variables
    "ralston-2017": "PMC5684266",            # weekly sets and strength
    "schoenfeld-2021": "PMC7927075",         # load and rep ranges
    "refalo-2023": "PMC9935748",             # proximity to failure
    "plotkin-2022": "PMC9528903",            # progressive overload
    "bell-2023": "PMC10511399",              # deload, expert consensus
    "coleman-2024": "PMC10809978",           # deload, trial
    "singer-2024": "PMC11349676",            # rest between sets
    "ralston-2018": "PMC6081873",            # weekly frequency and strength
    "cuthbert-2021": "PMC8363540",           # frequency in trained people
    "iversen-2021": "PMC8449772",            # time-efficient training
    "jager-2017": "PMC5477153",              # protein
    "craven-2022": "PMC9584849",             # sleep loss
    "cunha-2023": "PMC10354314",             # sleep interventions
}
CHANGES = (
    "Shortened: methods, study selection, risk of bias, tables, figures, citation numbers, references and "
    "end matter are left out, as are sentences about drop sets, supersets and similar techniques."
)
LEFT_OUT = re.compile(
    r"method|study selection|search results|risk of bias|small study bias|study quality|sensitivity|study characteristics"
    r"|characteristics of (the )?included|overview of the included|supplement|acknowledg|author|contribution|funding"
    r"|declaration|conflict|competing|ethics|consent|availab|footnote|reference|associated data|abbreviation"
    r"|publisher|contributor|institutional review|^advanced time-saving", re.IGNORECASE)
# Efe's decision: the coach does not suggest these, so it does not get to read about them
TECHNIQUES = re.compile(
    r"\b(drop|super|cluster|paired|compound|giant)[-\s]?sets?\b|\brest[-\s]pause|\bpre-?exhaust|sarcoplasma stimulating"
    r"|\badvanced (time-saving |resistance |training |RT )*(technique|method)", re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<!\bal\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bvs\.)(?<!\bFig\.)(?<=[.!?])\s+(?=[A-Z(])")
SKIPPED_TAGS = {"table-wrap", "fig", "disp-formula", "fn", "boxed-text", "supplementary-material", "sec", "title"}


def sentences(text: str) -> list[str]:
    return SENTENCE_END.split(text)


def clean(text: str) -> str:
    text = " ".join(text.split())
    text = re.sub(r"\[[\s,;–‒-]*\]|\([\s,;–‒-]*\)", "", text)        # what is left of citation numbers
    text = re.sub(r"\s+([.,;:)\]])", r"\1", " ".join(text.split()))
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return " ".join(s for s in sentences(text) if not TECHNIQUES.search(s)).strip()


def raw_text(element) -> str:
    """All text, without tables, figures and numbered citations ("[12]"). "Smith et al., 2019" stays."""
    parts = [element.text or ""]
    for child in element:
        inner = raw_text(child) if child.tag not in SKIPPED_TAGS else ""
        if child.tag == "xref" and child.get("ref-type") == "bibr" and re.fullmatch(r"[\s\d,–‒-]*", inner):
            inner = ""
        parts += [inner, child.tail or ""]
    return "".join(parts)


def paragraphs(section) -> list[str]:
    found = []
    for child in section:
        if child.tag in ("p", "list"):
            items = child.iter("list-item") if child.tag == "list" else [child]
            found += [text for item in items if (text := clean(raw_text(item)))]
    return found


def section_lines(section, path=()) -> list[str]:
    title = section.find("title")
    name = clean(raw_text(title)) if title is not None else ""
    name = re.sub(r"^[\d.]+\s*", "", name).rstrip(":")
    if LEFT_OUT.search(name):
        return []
    path = (*path, name) if name else path
    lines = []
    if texts := paragraphs(section):
        lines += ["## " + " > ".join(path), *texts]
    for child in section.findall("sec"):
        lines += section_lines(child, path)
    return lines


def to_markdown(source_id: str, pmcid: str, xml: str) -> str:
    article = ET.fromstring(xml)
    meta = article.find(".//article-meta")
    licence = ET.tostring(meta.find(".//license"), encoding="unicode")
    match = re.search(r"creativecommons\.org/licenses/by/([\d.]+)", licence)
    if not match and not re.search(r"Creative Commons Attribution License \(CC BY\)", licence):
        raise SystemExit(f"{source_id}: no CC BY licence found, not saved")
    version = match.group(1) if match else "4.0"
    # Some papers have no contrib-type, so only contributors marked as something else are skipped
    names = [f"{n.findtext('given-names', '')} {n.findtext('surname', '')}".strip()
             for c in meta.findall("contrib-group/contrib") if c.get("contrib-type", "author") == "author"
             for n in c.findall(".//name")]
    if not names:
        raise SystemExit(f"{source_id}: no authors found, and CC BY needs them")
    doi = meta.findtext("article-id[@pub-id-type='doi']")
    head = {
        "id": source_id,
        "title": " ".join("".join(meta.find(".//article-title").itertext()).split()),
        "authors": ", ".join(names),
        "year": source_id[-4:],
        "journal": article.findtext(".//journal-title"),
        "url": f"https://doi.org/{doi}",
        "pmcid": pmcid,
        "license": f"CC BY {version}",
        "license_url": f"https://creativecommons.org/licenses/by/{version}/",
        "changes": CHANGES,
    }
    lines = []
    for abstract in meta.findall("abstract"):
        if abstract.get("abstract-type") in (None, "summary", "key-points"):
            texts = paragraphs(abstract)
            for section in abstract.findall("sec"):
                if not LEFT_OUT.search(section.findtext("title") or ""):
                    texts += paragraphs(section)
            if texts:
                lines += ["## Abstract", *texts]
    for section in article.find("body").findall("sec"):
        lines += section_lines(section)
    return "---\n" + "\n".join(f"{k}: {v}" for k, v in head.items()) + "\n---\n\n" + "\n\n".join(lines) + "\n"


def download(pmcid: str) -> str:
    for attempt in range(5):
        try:
            with urllib.request.urlopen(URL.format(pmcid), timeout=30) as response:
                return response.read().decode("utf-8")
        except OSError as e:  # the service answers 500 now and then
            error = e
            time.sleep(attempt + 1)
    raise SystemExit(f"{pmcid}: could not be downloaded: {error}")


if __name__ == "__main__":
    SOURCES.mkdir(exist_ok=True)
    with ThreadPoolExecutor(5) as pool:
        for (source_id, pmcid), xml in zip(PAPERS.items(), pool.map(download, PAPERS.values())):
            text = to_markdown(source_id, pmcid, xml)
            (SOURCES / f"{source_id}.md").write_text(text, encoding="utf-8", newline="\n")
            print(f"{source_id}: {len(text.split())} words")
