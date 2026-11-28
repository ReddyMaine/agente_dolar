import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from main import app, get_overview, api_list_leads


def run_smoke_tests():

    overview = get_overview()
    assert "stats" in overview
    assert overview["stats"]["total_leads"] > 0
    assert overview["stats"]["relevant_leads"] > 0

    rel = api_list_leads(bucket="relevant", search=None, category=None, min_score=None, limit=50)
    queue = api_list_leads(bucket="will_receive", search=None, category=None, min_score=None, limit=50)
    sent = api_list_leads(bucket="sent", search=None, category=None, min_score=None, limit=50)

    print("Overview stats:", overview["stats"])
    print(f"Buckets verified -> Relevant: {rel['count']}, Will Receive: {queue['count']}, Sent: {sent['count']}")
    sample = rel["leads"][0]
    print("\nSample Trigger Message:\n" + "-" * 40)
    print(sample["trigger_message"])
    print("-" * 40)


if __name__ == "__main__":
    run_smoke_tests()
