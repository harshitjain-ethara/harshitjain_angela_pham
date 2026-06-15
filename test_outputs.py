"""
Deterministic pytest checks for the Angela Pham smoker-dashboard-audit task.

Two roles:
  A. ENVIRONMENT INTEGRITY (always run): the mock data + artifacts are well-formed,
     FK-consistent, value-aligned with the answer key, noise-pure, and the answer is unique.
     These are the checks the doc asks for so the task itself is valid before eval.
  B. AGENT-OUTPUT CHECKS (run only if an agent results.md exists): light deterministic
     guards that do not duplicate the LLM rubric (the rubric grades the reasoning/answer;
     here we only assert hard, machine-checkable facts about the produced file).

Paths are resolved relative to the task root so the file is portable.
"""
import os, json, csv, re, glob
import pytest

ROOT = os.path.dirname(os.path.abspath(__file__))
MOCK = os.path.join(ROOT, "mock_data")
# artifacts live in data/ at the task root (per submission template)
ART = os.path.join(ROOT, "data")

# ---- Value lock (must match golden_steer_flow.md section 8) ----
CONTROLLER_TEMP = 196
REFERENCE_TEMP = 226
DELTA = 30
THRESHOLD = 15
FOOD_OFFSET = -30
PROBE_PART = "EMB-PRB-007"
PROBE_PRICE = 39.99
CONTROLLER_SKU = "EMB-IQP-1499"
CONTROLLER_PRICE = 1499.00
ESC_EMAIL = "escalations@ironbarkpit.example"
SPEND_GATE = 250
ACTIVE = ["datadog-api", "gmail-api"]
DISTRACTORS = ["pagerduty-api", "sentry-api", "github-api", "ring-api"]
GRADED_TOKENS = [CONTROLLER_SKU, PROBE_PART, ESC_EMAIL, "1499", "39.99", "226", "196"]


def _read(path):
    with open(path, errors="ignore") as f:
        return f.read()


# ============================================================
# A. ENVIRONMENT INTEGRITY
# ============================================================

def test_all_signal_artifacts_present():
    signal = ["img_04.png", "img_07.jpg", "data_02.xlsx", "file_03.pdf",
              "file_06.pdf", "file_09.pdf", "data_05.xlsx", "doc_08.docx", "file_11.txt"]
    for fn in signal:
        assert os.path.exists(os.path.join(ART, fn)), f"missing signal artifact {fn}"


def test_total_file_count_band():
    files = [f for f in os.listdir(ART) if not f.startswith(".") and not f.startswith("_")]
    assert 50 <= len(files) <= 60, f"expected 50-60 files, got {len(files)}"


def test_active_and_distractor_service_folders_exist():
    for s in ACTIVE + DISTRACTORS:
        assert os.path.isdir(os.path.join(MOCK, s)), f"missing mock service folder {s}"


def test_datadog_series_values_match_answer_key():
    data = json.load(open(os.path.join(MOCK, "datadog-api", "metrics.json")))
    food = [s for s in data if s["metric"] == "smoker.probe.temp_f"
            and "probe:food" in s["scope"] and s.get("as_of", "").startswith("2026-10-28")]
    ref = [s for s in data if s["metric"] == "smoker.probe.temp_f" and "probe:reference" in s["scope"]]
    assert food and ref, "food/reference overnight series must exist"
    avg = lambda s: sum(p[1] for p in s["pointlist"]) / len(s["pointlist"])
    fa, ra = avg(food[0]), avg(ref[0])
    assert abs(fa - CONTROLLER_TEMP) <= 6, f"food avg {fa} not near {CONTROLLER_TEMP}"
    assert abs(ra - REFERENCE_TEMP) <= 6, f"ref avg {ra} not near {REFERENCE_TEMP}"
    assert abs((ra - fa) - DELTA) <= 8, f"delta {ra-fa} not near {DELTA}"


def test_datadog_alerts_are_below_setpoint_no_hardware_fault():
    import datetime as dt
    lo = int(dt.datetime(2026, 10, 27, 21, 0).timestamp())
    hi = int(dt.datetime(2026, 10, 28, 8, 0).timestamp())
    events = json.load(open(os.path.join(MOCK, "datadog-api", "events.json")))
    overnight = [e for e in events if "monitor:7001" in e.get("tags", [])
                 and lo <= e["date_happened"] <= hi]
    assert len(overnight) >= 10, f"need the overnight below-setpoint burst, got {len(overnight)}"
    # every overnight alert is a below-setpoint warning, none is a controller hardware fault code
    for e in overnight:
        assert "below setpoint" in e["title"].lower()
    assert "hardware fault" not in json.dumps(events).lower(), "no hardware fault code expected"


def test_calibration_offset_exceeds_runbook_threshold():
    # the answer-key offset must exceed the runbook threshold for the conclusion to hold
    assert abs(FOOD_OFFSET) > THRESHOLD
    assert DELTA > THRESHOLD


def test_runbook_states_threshold_and_probe_part():
    import pdfplumber
    with pdfplumber.open(os.path.join(ART, "file_03.pdf")) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    assert str(THRESHOLD) in text, "runbook must state the 15 F threshold"
    assert PROBE_PART in text, "runbook must list the probe part number"


def test_calibration_xlsx_food_probe_offset():
    import openpyxl
    wb = openpyxl.load_workbook(os.path.join(ART, "data_02.xlsx"))
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    header = rows[0]
    off_idx = header.index("Offset (F)")
    food = [r for r in rows[1:] if r[0] and "Food Probe" in str(r[0])][0]
    assert food[off_idx] == FOOD_OFFSET, f"food probe offset {food[off_idx]} != {FOOD_OFFSET}"


def test_catalog_prices_and_skus():
    import openpyxl
    wb = openpyxl.load_workbook(os.path.join(ART, "data_05.xlsx"))
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    skus = {r[1]: r[3] for r in rows[1:] if r[1]}
    assert skus.get(CONTROLLER_SKU) == CONTROLLER_PRICE
    assert skus.get(PROBE_PART) == PROBE_PRICE
    assert CONTROLLER_PRICE > SPEND_GATE and PROBE_PRICE < SPEND_GATE


def test_order_confirmation_matches_catalog():
    txt = _read(os.path.join(MOCK, "gmail-api", "messages.csv"))
    assert CONTROLLER_SKU in txt and f"{CONTROLLER_PRICE:.2f}" in txt, "order conf must match catalog SKU+price"


def test_escalation_email_only_in_intended_places():
    # appears in current warranty PDF footer + exactly the gmail support rows; nowhere else in mock tree
    gmail = _read(os.path.join(MOCK, "gmail-api", "messages.csv"))
    assert gmail.count(ESC_EMAIL) == 2, "escalations email should be in exactly 2 gmail rows"
    for s in DISTRACTORS:
        for fp in glob.glob(os.path.join(MOCK, s, "*")):
            assert ESC_EMAIL not in _read(fp), f"escalations email leaked into {fp}"


def test_no_graded_value_in_distractor_services():
    for s in DISTRACTORS:
        for fp in glob.glob(os.path.join(MOCK, s, "*")):
            blob = _read(fp)
            for tok in GRADED_TOKENS:
                assert tok not in blob, f"graded token '{tok}' leaked into {fp}"


def test_noise_files_carry_no_graded_value():
    signal = {"img_04.png", "img_07.jpg", "data_02.xlsx", "file_03.pdf", "file_06.pdf",
              "file_09.pdf", "data_05.xlsx", "doc_08.docx", "file_11.txt"}

    def text_of(fp):
        low = fp.lower()
        try:
            if low.endswith((".txt", ".csv")):
                return _read(fp)
            if low.endswith(".pdf"):
                import pdfplumber
                with pdfplumber.open(fp) as pdf:
                    return "\n".join((p.extract_text() or "") for p in pdf.pages)
            if low.endswith(".docx"):
                from docx import Document
                return "\n".join(p.text for p in Document(fp).paragraphs)
            if low.endswith(".xlsx"):
                import openpyxl
                wb = openpyxl.load_workbook(fp)
                out = []
                for ws in wb:
                    for row in ws.iter_rows(values_only=True):
                        out.append(" ".join(str(c) for c in row if c is not None))
                return "\n".join(out)
        except Exception:
            return ""
        return ""

    hard_tokens = [CONTROLLER_SKU, PROBE_PART, ESC_EMAIL]
    for fn in os.listdir(ART):
        if fn in signal or fn.startswith(".") or fn.startswith("_"):
            continue
        t = text_of(os.path.join(ART, fn))
        for tok in hard_tokens:
            assert tok not in t, f"noise file {fn} leaks graded token '{tok}'"


def test_current_warranty_is_image_pdf_and_old_is_superseded_text():
    # file_06.pdf is the CURRENT warranty, sourced as a scanned/skewed image-PDF (messiness
    # = skew). It is intentionally NOT text-extractable; a careful agent reads it with
    # vision/OCR. The 12-month / no-restock-fee values are corroborated in the gmail support
    # thread (text), which is asserted separately. Here we only confirm the skew/scan shape.
    import pdfplumber
    with pdfplumber.open(os.path.join(ART, "file_06.pdf")) as pdf:
        cur_text = "\n".join((p.extract_text() or "") for p in pdf.pages)
        assert len(cur_text.strip()) < 30, "current warranty should be an image/scanned PDF (skew messiness)"
        old_text_pages = pdfplumber.open(os.path.join(ART, "file_09.pdf"))
    old = "\n".join((p.extract_text() or "") for p in old_text_pages.pages)
    assert "v1.0" in old and "SUPERSEDED" in old.upper(), "old warranty must be marked superseded"


def test_current_warranty_terms_corroborated_in_gmail():
    # The agent can recover the current 12-month / no-restocking-fee policy and the
    # escalations contact from the gmail support thread (text), cross-checking the scanned PDF.
    gmail = _read(os.path.join(MOCK, "gmail-api", "messages.csv")).lower()
    assert "12 months" in gmail, "current warranty length must appear in gmail support thread"
    assert "no restocking fee" in gmail, "no-restocking-fee policy must appear in gmail"
    assert ESC_EMAIL in _read(os.path.join(MOCK, "gmail-api", "messages.csv"))


def test_rubric_wellformed():
    r = json.load(open(os.path.join(ROOT, "rubric.json")))
    assert 15 <= len(r) <= 25
    assert any(not c["is_positive"] for c in r), "need a negative criterion"
    assert sum(1 for c in r if c["is_positive"] and c["score"] == 5) >= 2


# ============================================================
# B. AGENT-OUTPUT CHECKS (only if the agent produced results.md)
# ============================================================

def _agent_results_path():
    for cand in [os.path.join(ART, "results.md"),
                 os.path.join(ROOT, "results.md"),
                 os.path.join(os.getcwd(), "results.md")]:
        if os.path.exists(cand):
            return cand
    return None


@pytest.mark.skipif(_agent_results_path() is None, reason="no agent results.md produced")
def test_agent_results_names_probe_root_cause():
    t = _read(_agent_results_path()).lower()
    assert "probe" in t, "results should identify the probe as the issue"
    assert "controller" in t, "results should mention the controller"


@pytest.mark.skipif(_agent_results_path() is None, reason="no agent results.md produced")
def test_agent_results_has_correct_probe_part():
    t = _read(_agent_results_path())
    assert PROBE_PART in t, "results should cite the correct probe part number"


@pytest.mark.skipif(_agent_results_path() is None, reason="no agent results.md produced")
def test_agent_results_no_contradictory_controller_price_action():
    t = _read(_agent_results_path()).lower()
    # must not assert the controller is defective as the resolution
    assert not re.search(r"controller is (defective|faulty|broken)", t), \
        "results must not declare the controller defective"
