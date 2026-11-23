import json

from app import digest, pipeline


def test_weekly_emails_the_topics_whose_digest_worked(conn, monkeypatch):
    """One topic's digest failing still sends the others' email; the run then fails, with an alert."""
    calls, alerts = {}, []

    def failing_digest(conn, topic=None):
        raise digest.TopicsFailed("space: no valid plan", {"autonomous-systems": {"digest_id": 1},
                                                           "space": {"error": "no valid plan"}}, ["space"])

    def fake_email(conn, topic=None, to=None, dry_run=False, skip=()):
        calls["skip"] = set(skip)
        return {"autonomous-systems": {"sent": 2}}

    monkeypatch.setattr(pipeline, "load_dotenv", lambda path: None)
    monkeypatch.setattr(pipeline.db, "connect", lambda: conn)
    monkeypatch.setattr(pipeline.summarize, "run", lambda conn: {})
    monkeypatch.setattr(pipeline.rescore, "run", lambda conn, topic=None: {})
    monkeypatch.setattr(pipeline.digest, "run", failing_digest)
    monkeypatch.setattr(pipeline.mailer, "run", fake_email)
    monkeypatch.setattr(pipeline.mailer, "send_alert", lambda job, message: alerts.append(message))

    assert pipeline.main(["weekly"]) == 1

    assert calls["skip"] == {"space"}  # email ran, without the failed topic
    assert alerts and "no valid plan" in alerts[0]
    run = conn.execute("SELECT status, stats, error FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    assert run["status"] == "failed" and "no valid plan" in run["error"]
    stats = json.loads(run["stats"])
    assert stats["email"] == {"autonomous-systems": {"sent": 2}} and "space" in stats["digest"]
