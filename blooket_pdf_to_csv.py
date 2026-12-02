import re
import csv
import sys

import pymupdf


INVISIBLE_RE = re.compile(
    "[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f"
    "\u115f\u1160\u200b-\u200d\u2060\u3164\ufeff]"
)


def clean_text(text):
    return re.sub(r"\s+", " ", INVISIBLE_RE.sub("", text)).strip()


def weight_from_font_name(font):
    name = font.lower()
    if "black" in name or "heavy" in name or "extrabold" in name or "ultrabold" in name:
        return 900
    if "semibold" in name or "demibold" in name:
        return 600
    if "bold" in name:
        return 700
    return None


def get_font_weight(doc, font, cache):
    # Newer Blooket PDFs use the same embedded font name for both regular and
    # bold text, so read the descriptor's FontWeight instead of relying on a
    # "Bold" suffix in the font name.
    if font in cache:
        return cache[font]

    weight = None
    match = re.search(r"\((\d+)\s+0\s+R\)", font)
    if match:
        font_xref = int(match.group(1))
        kind, value = doc.xref_get_key(font_xref, "FontDescriptor")
        if kind == "xref":
            desc_xref = int(value.split()[0])
            wkind, wvalue = doc.xref_get_key(desc_xref, "FontWeight")
            if wkind in ("int", "float"):
                weight = float(wvalue)

    if weight is None:
        weight = weight_from_font_name(font)

    cache[font] = weight
    return weight


def gather_page_spans(doc, page, weight_cache):
    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                if span["font"] in ("ArialMT", "TitanOne"):
                    continue
                if "Question Set" in span["text"] or "Answer Key" in span["text"]:
                    continue
                if not span["text"].strip():
                    continue
                span = dict(span)
                span["weight"] = get_font_weight(doc, span["font"], weight_cache)
                spans.append(span)
    return spans


def order_spans(spans):
    spans = sorted(spans, key=lambda s: s["bbox"][1])
    rows = []
    cur = []
    for span in spans:
        if not cur or abs(span["bbox"][1] - cur[0]["bbox"][1]) <= 6:
            cur.append(span)
        else:
            rows.append(cur)
            cur = [span]
    if cur:
        rows.append(cur)
    ordered = []
    for row in rows:
        ordered.extend(sorted(row, key=lambda s: s["bbox"][0]))
    return ordered


def classify_options(questions):
    counts = {}
    weights = {}
    for question in questions:
        for option in question["options"]:
            font = option["font"]
            counts[font] = counts.get(font, 0) + 1
            if option["weight"] is not None:
                weights[font] = option["weight"]

    correct_fonts = set()
    if weights:
        max_weight = max(weights.values())
        min_weight = min(weights.values())
        if max_weight > min_weight:
            correct_fonts = {font for font in weights if weights[font] == max_weight}

    if not correct_fonts:
        for font in counts:
            weight = weight_from_font_name(font)
            if weight is not None and weight >= 600:
                correct_fonts.add(font)

    if not correct_fonts and len(counts) > 1:
        sorted_fonts = sorted(counts, key=counts.get, reverse=True)
        correct_fonts.add(sorted_fonts[1])

    for question in questions:
        for option in question["options"]:
            option["correct"] = option["font"] in correct_fonts


def extract(pdf_path):
    doc = pymupdf.open(pdf_path)
    qre = re.compile(r"^(\d{1,3})\.\s*(.*)$")
    ore = re.compile(r"^([a-e])\)\s*(.*)$")
    weight_cache = {}

    questions = []
    cur = None

    for pno in range(doc.page_count):
        page = doc[pno]
        for span in order_spans(gather_page_spans(doc, page, weight_cache)):
            text = clean_text(span["text"])
            if not text:
                continue
            size = round(span["size"], 1)
            x0 = span["bbox"][0]
            col = "R" if x0 > page.rect.width * 0.4 else "L"

            m = qre.match(text)
            if m and (cur is None or int(m.group(1)) == len(questions) + 1):
                cur = {"question": m.group(2).strip(), "options": [], "last": {}}
                questions.append(cur)
                continue

            m = ore.match(text)
            if m and cur is not None:
                opt = {
                    "text": m.group(2).strip(),
                    "correct": False,
                    "font": span["font"],
                    "weight": span["weight"],
                }
                cur["options"].append(opt)
                cur["last"][col] = opt
                continue

            if cur is None:
                continue
            if size > 14.5:
                continue
            if size > 12.5:
                cur["question"] = clean_text(cur["question"] + " " + text)
            elif col in cur["last"]:
                opt = cur["last"][col]
                opt["text"] = clean_text(opt["text"] + " " + text)

    classify_options(questions)
    return questions


def build_row(q):
    options = q["options"]
    corrects = [o for o in options if o["correct"]]
    primary = corrects[0] if corrects else (options[0] if options else {"text": ""})
    distractors = [o["text"] for o in options if o is not primary]
    while len(distractors) < 3:
        distractors.append("")
    return [q["question"], primary["text"]] + distractors[:3]


def write_csv(questions, out_path):
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["Question", "Correct Answer", "Incorrect Answer 1", "Incorrect Answer 2", "Incorrect Answer 3"]
        )
        for q in questions:
            writer.writerow(build_row(q))


def main():
    pdf = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\21Eri\Downloads\AI Builder Blooket _ Blooket.pdf"
    out = sys.argv[2] if len(sys.argv) > 2 else "AI Builder Blooket.csv"
    questions = extract(pdf)
    write_csv(questions, out)

    no_correct = [q["question"] for q in questions if not any(o["correct"] for o in q["options"])]
    bad_count = [(q["question"], len(q["options"])) for q in questions if len(q["options"]) != 4]
    print(f"Parsed {len(questions)} questions -> {out}")
    if no_correct:
        print("WARNING missing correct answer:", no_correct)
    if bad_count:
        print("WARNING option counts != 4:")
        for qtext, n in bad_count:
            print(f"   ({n}) {qtext}")


if __name__ == "__main__":
    main()
