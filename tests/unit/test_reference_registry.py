import pytest
from sqlalchemy import inspect as sa_inspect

from src.server.application.routers.reference import REFERENCE_REGISTRY
from src.shared.schemas import ReferenceCatalog

def test_registry_covers_all_catalog_fields() -> None:
    assert set(REFERENCE_REGISTRY) == set(ReferenceCatalog.model_fields)

def test_registry_has_19_reference_books() -> None:
    assert len(REFERENCE_REGISTRY) == 19

@pytest.mark.parametrize("name", sorted(REFERENCE_REGISTRY))
def test_schema_fields_exist_in_orm_model(name: str) -> None:
    entry = REFERENCE_REGISTRY[name]
    columns = {attr.key for attr in sa_inspect(entry.model).column_attrs}
    assert set(entry.schema.model_fields) <= columns, name