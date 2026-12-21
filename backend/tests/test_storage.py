"""Object storage backends: immutability, encryption request, key safety."""

from __future__ import annotations

import pytest


@pytest.fixture
def s3(monkeypatch):
    from moto import mock_aws

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    with mock_aws():
        import boto3

        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(Bucket="vidhi-test", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        yield client


def test_s3_store_roundtrip_immutable_and_encrypted(s3):
    from app.storage import S3ObjectStore

    store = S3ObjectStore("vidhi-test", prefix="prod", client=s3)
    store.put("tenants/t1/originals/ab/abc.pdf", b"original")
    store.put("tenants/t1/originals/ab/abc.pdf", b"different bytes")  # ignored: immutable
    assert store.get("tenants/t1/originals/ab/abc.pdf") == b"original"
    head = s3.head_object(Bucket="vidhi-test", Key="prod/tenants/t1/originals/ab/abc.pdf")
    assert head["ServerSideEncryption"] == "AES256"
    store.delete("tenants/t1/originals/ab/abc.pdf")
    assert not store.exists("tenants/t1/originals/ab/abc.pdf")
    with pytest.raises(ValueError):
        store.put("../escape", b"x")


def test_local_store_rejects_path_traversal(tmp_path):
    from app.storage import LocalObjectStore

    store = LocalObjectStore(tmp_path)
    with pytest.raises(ValueError):
        store.put("../outside.txt", b"x")


def test_upload_flow_on_s3_backend(s3, monkeypatch, client, register, case_pdf, ingest):
    monkeypatch.setenv("VIDHI_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("VIDHI_S3_BUCKET", "vidhi-test")
    from app import config, storage

    config.get_settings.cache_clear()
    storage.reset_store()
    api = register()
    m = api.post("/api/matters", json={"title": "S3 matter"}).json()
    d = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")}).json()
    ingest()
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()["status"] == "ready"
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}/original").content == case_pdf
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket="vidhi-test")["Contents"]]
    assert len(keys) == 1 and keys[0].endswith(".pdf")
