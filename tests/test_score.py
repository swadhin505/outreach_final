"""Scoring and gates are plain code: same input -> same output. Run: python tests/test_score.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.score import amounts_cr, gate, score

INV = {"name": "RBL Bank", "investor_type": "Bank / NBFC", "investor_group": "institutional",
       "evidence": "commitment_to_a_fund", "india_link": "india_based", "enriched": 1, "active": 1,
       "org_kind": "bank_or_nbfc", "contact_email": None, "contact_page": "https://www.rbl.bank.in/contact"}
FACTS = [{"field": "identity", "verified": 1, "source_url": "https://a.com/x",
          "quote": "Our first venture debt fund had an anchor commitment of INR 50 crore from RBL Bank."},
         {"field": "identity", "verified": 1, "source_url": "https://b.com/y", "quote": "RBL Bank invested again."},
         {"field": "identity", "verified": 0, "source_url": "https://c.com/z", "quote": "unverified ₹9,000 crore"}]


def test_score_is_deterministic_and_explained():
    pts, why = score(INV, FACTS)
    assert pts == score(INV, FACTS)[0] == 30 + 15 + 15 + 10 + 8 + 5 + 5 + 10, (pts, why)
    assert any("venture debt" in w for w in why) and len(why) == 8
    assert all(w.startswith("+") for w in why)


def test_unverified_facts_never_count():
    only_bad = [FACTS[2]]
    assert not any("amount" in w for w in score(INV, only_bad)[1])


def test_gates():
    assert gate(INV) is None
    assert "India" in gate(INV | {"india_link": "none_stated"})
    assert "description" in gate(INV | {"name": "a family office"})
    assert "website" in gate(INV | {"active": 0})
    assert "competing" in gate(INV | {"org_kind": "competing_venture_debt_or_private_credit_manager"})


def test_amounts():
    assert round(amounts_cr("IFC committed $25 million")[0], 2) == 233.75
    assert amounts_cr("a ₹500 crore fund, Rs 2,000 Cr corpus, 50 lakh") == [500, 2000, 0.5]
    assert amounts_cr("in 2026 m and 25 million") == []


def test_rerank_keeps_investors_already_in_outreach():
    from src import score as sc
    from src import tracker
    conn = tracker.connect(":memory:")
    cols = "run_id, name, norm_name, investor_type, investor_group, evidence, india_link, enriched, active, org_kind, stage"
    rows = [(1, f"Bank {i}", f"bank {i}", "Bank / NBFC", "institutional", "own_mandate_or_platform", "india_based",
             1, 1, "bank_or_nbfc", "verified") for i in range(20)]
    rows.append((1, "Weak Bank", "weak bank", "Bank / NBFC", "institutional", None, "india_based", 1, 1, None, "drafted"))
    conn.executemany(f"INSERT INTO investors ({cols}) VALUES ({','.join('?' * 11)})", rows)
    top = sc.rank(conn, 1)
    assert len(top) == sc.K["top_n"] and "Weak Bank" in [t["name"] for t in top]  # in outreach -> keeps its slot
    assert conn.execute("SELECT stage FROM investors WHERE name='Weak Bank'").fetchone()[0] == "drafted"
    sc.rank(conn, 1)  # re-ranking twice is stable
    assert conn.execute("SELECT COUNT(*) FROM investors WHERE rank IS NOT NULL").fetchone()[0] == sc.K["top_n"]


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
