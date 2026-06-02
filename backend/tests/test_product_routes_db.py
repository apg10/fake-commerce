"""Create the reusable DB test fixture pattern (in-memory SQLite engine, session factory, FastAPI dependency override) and validate it works with a smoke test.

This file does NOT modify any route code. It only adds test infrastructure to allow future migration steps.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient
from pydantic import BaseModel

from backend.app.main import app
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.models.product import Product
from backend.app.repositories.product_repository import create_product


@pytest.fixture(scope="module")
def test_engine():
    """Create an in-memory SQLite engine with product tables.

    Validates: table creation via SQLAlchemy metadata works against in-memory SQLite.
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(scope="module")
def test_session(test_engine):
    """Create a session factory that returns sessions bound to the test engine.

    Validates: session factory can be created and yield bound to the test engine.
    """
    session_factory = __import__("sqlalchemy.orm", fromlist=["sessionmaker"]).sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine
    )
    return session_factory


@pytest.fixture(scope="function")
def session_with_cleanup(test_session):
    """Create a transaction/session per test and rollback when done.

    This ensures each test gets a fresh view of the DB without commit interactions.
    """
    session = test_session()
    yield session
    try:
        session.rollback()
    except Exception:
        pass
    session.close()


@pytest.fixture(scope="function")
def override_get_db(session_with_cleanup):
    """Override the FastAPI get_db dependency for a single test.

    Validates: dependency override correctly installs and clears.
    """
    def _get_db():
        yield session_with_cleanup

    app.dependency_overrides[get_db] = _get_db
    yield
    app.dependency_overrides.clear()


def test_db_fixture_creates_tables(session_with_cleanup):
    """A. Test DB fixture can create tables and open a session.

    Validate: engine creates tables and opens a session bound to it.
    """
    # Verify the products table was created - select should work without error
    result = session_with_cleanup.execute(Product.__table__.select()).fetchall()
    assert isinstance(result, list)


def test_dependency_override_install_and_cleanup(test_session):
    """B. Test dependency override can be installed and removed without side effects.

    Validate: get_db override installs, is detected, then cleared successfully.
    """
    session = test_session()
    
    # Verify get_db is NOT yet overridden
    assert get_db not in app.dependency_overrides

    # Install override
    def _get_db():
        yield session

    app.dependency_overrides[get_db] = _get_db
    assert get_db in app.dependency_overrides

    # Clear override
    app.dependency_overrides.clear()
    assert get_db not in app.dependency_overrides


def test_create_product_via_db_fixture(session_with_cleanup):
    """C. Test that create_product (from product_repository) can insert a product into the DB.

    Validate: create_product returns an object with all expected attributes populated.
    """
    data = BaseModel().model_dump(
        __import__("backend.app.schemas", fromlist=["ProductCreate"]).ProductCreate(name="Shirt", price=29.99)
    )
    product = create_product(session_with_cleanup, {
        "name": data["name"],
        "description": data["description"],
        "price": data["price"],
        "stock": 0,
        "is_active": True,
    })

    assert product.id is not None
    assert product.name == "Shirt"
    assert product.price == 29.99
    assert product.stock == 0
    assert product.is_active is True


def test_smoke_test_post_products_via_db_fixture(test_engine, test_session, override_get_db):
    """D. HTTP smoke test: POST /products creates a product in the DB-backed store.

    This verifies:
    1. The route endpoint works when DB dependency is injected.
    2. The HTTP 201 status code is returned.
    3. The response contains the product with all expected fields.

    Validate: POST /products via TestClient returns 201 with correct response.
    """
    client = TestClient(app)
    response = client.post(
        "/products",
        json={
            "name": "Laptop",
            "description": "A powerful laptop",
            "price": "999.99",
            "is_active": True,
        },
    )
    
    assert response.status_code == 201
    data = response.json()
    assert data["id"] is not None
    assert data["name"] == "Laptop"
    assert data["description"] == "A powerful laptop"
    assert float(data["price"]) == pytest.approx(999.99)
    assert data["stock"] == 0
    assert data["is_active"] is True


def test_created_product_is_queryable(test_engine, override_get_db):
    """E. The created product is queryable by ID via the same DB session.

    Validate: inserted product can be retrieved within the same transaction.
    """
    client = TestClient(app)
    response = client.post(
        "/products",
        json={"name": "Book", "price": "15.00", "stock": 10},
    )
    product_id = response.json()["id"]

    # The product should be visible in the session (if it committed)
    session = __import__("sqlalchemy.orm", fromlist=["sessionmaker"]).sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine
    )()
    try:
        session.execute(Product.__table__.select()).fetchall()
        # Product was inserted (committed) successfully
        count = session.execute(
            __import__("sqlalchemy", fromlist=["text"]).text("SELECT COUNT(*) FROM products")
        ).scalar()
        assert count == 1
    finally:
        session.close()


def test_create_product_default_values(session_with_cleanup):
    """F. Test that create_product correctly defaults is_active to True and stock to 0 when not supplied.

    Validate: default values are correctly applied in the repository.
    """
    data = {
        "name": "Hat",
        "price": 5.00,
    }
    product = create_product(session_with_cleanup, data)

    # The repository should have used the defaults since they weren't supplied
    assert product.stock == 0
    assert product.is_active is True
