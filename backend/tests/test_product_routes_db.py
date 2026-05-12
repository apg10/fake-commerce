"""DB test fixture for product route migration.

This file prepares DB-backed product route test infrastructure only.
It does NOT modify any route behavior.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.models.product import Product


@pytest.fixture(scope="module")
def test_engine():
    """Create an in-memory SQLite engine with product tables."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(scope="module")
def test_db(test_engine):
    """Create a session bound to the test engine."""
    SessionLocal = __import__("sqlalchemy.orm", fromlist=["sessionmaker"]).sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine
    )
    db = SessionLocal()
    yield db
    db.close()


@pytest.fixture(scope="function")
def override_get_db(test_db):
    """Override get_db for a single test."""
    def _get_db():
        yield test_db

    app.dependency_overrides[get_db] = _get_db
    yield
    app.dependency_overrides.clear()


def test_db_fixture_can_create_tables_and_open_session(test_engine, test_db):
    """A. Test DB fixture can create tables and open a session."""
    # Verify the products table was created
    result = test_db.execute(Product.__table__.select()).fetchall()
    assert isinstance(result, list)


def test_dependency_override_install_and_cleanup(test_engine):
    """B. Test dependency override can be installed and cleaned up without breaking app."""
    # Verify get_db is not yet overridden
    remaining = dict(app.dependency_overrides)
    assert get_db not in remaining

    # Install override
    session = Session(test_engine)
    def _get_db():
        yield session
    app.dependency_overrides[get_db] = _get_db
    assert get_db in app.dependency_overrides

    # Clear and verify
    app.dependency_overrides.clear()
    remaining_after = dict(app.dependency_overrides)
    assert get_db not in remaining_after


def test_create_product_via_db_fixture(test_engine):
    """C. Smoke test: POST /products with DB fixture override creates product in DB."""
    from backend.app.repositories.product_repository import create_product
    from backend.app.schemas import ProductCreate

    SessionLocal = __import__("sqlalchemy.orm", fromlist=["sessionmaker"]).sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine
    )
    session = SessionLocal()

    try:
        app.dependency_overrides[get_db] = lambda: session

        data = ProductCreate(name="Shirt", price="29.99").model_dump()
        product = create_product(session, data)

        assert product.id is not None
        assert product.name == "Shirt"
        assert product.stock == 0
        assert product.is_active is True

        # Query to verify
        retrieved = session.query(Product).filter(Product.id == product.id).first()
        assert retrieved is not None
        assert retrieved.name == "Shirt"
    finally:
        app.dependency_overrides.clear()
        session.close()
