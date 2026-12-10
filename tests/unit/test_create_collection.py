import copy
import json
from pathlib import Path

from scripts.create_collection import expected_schema, schema_differences

SPEC = json.loads(Path("infrastructure/vector/collection.json").read_text())


def api_form(spec):
    """The API returns camelCase keys for the same schema."""
    spec = copy.deepcopy(spec)
    return {
        "dataSchema": spec["data_schema"],
        "vectorSchema": {
            name: {"denseVector": field["dense_vector"]}
            for name, field in spec["vector_schema"].items()
        },
    }


def test_spec_declares_768_dim_embedding_and_provenance_fields():
    fields, vectors = expected_schema(SPEC)
    assert vectors == {"embedding": 768}
    assert {"chunk_id", "snapshot_id", "embedding_model", "source_url"} <= set(fields)


def test_identical_schema_in_api_form_has_no_differences():
    assert schema_differences(SPEC, api_form(SPEC)) == []


def test_detects_wrong_dimension_and_missing_field():
    actual = api_form(SPEC)
    actual["vectorSchema"]["embedding"]["denseVector"] = {"dimensions": 3072}
    del actual["dataSchema"]["properties"]["snapshot_id"]
    assert schema_differences(SPEC, actual) == [
        "data.snapshot_id: want string, got None",
        "vector.embedding: want 768, got 3072",
    ]
