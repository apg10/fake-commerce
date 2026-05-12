# BE-007-A1 — Product Route DB Migration Plan

## 1. Objective

Create a step-by-step migration plan for moving the Product API from in-memory storage to DB-backed repository usage in future tasks. This task does NOT implement any migration — it produces a safe, reviewed plan for future coding workers.

## 2. Non-goals

The following are explicitly OUT OF SCOPE:

- **Do not migrate Category routes yet.** Category migration is a future task.
- **Do not add authentication or authorization.**
- **Do not add payments, orders, or carts.**
- **Do not add any frontend changes.**
- **Do not add Alembic/migrations yet** unless a future task explicitly allows it.
- **Do not rewrite all product routes in one task.** Migration is broken into small, test-gated sub-tasks.

## 3. Current Product Route Behavior to Preserve

The migration must preserve the exact API behavior below:

| Endpoint | Status | Current Behavior |
|---|---|---|
| `POST /products` | 201 | Auto-increments ID; creates product with `ProductRead` response. Validates with `ProductCreate` schema (Pydantic 422 on invalid). |
| `GET /products` | 200 | Returns `list[ProductRead]`. Supports `is_active` filter (bool, nullable), `limit` param (1-100, default 100), `offset` param (>=0, default 0). |
| `GET /products/{product_id}` | 200/404 | Returns `ProductRead` if found; 404 if not found. |
| `PATCH /products/{product_id}` | 200/404/422 | Partial update using `ProductUpdate` (excludes unset fields). Returns 404 if not found; 422 if validation fails (e.g., empty name, negative price). |
| `DELETE /products/{product_id}` | 204/404 | Hard delete; returns empty 204 on success; 404 if not found. |

### Schema Details

**ProductCreate** (from `backend/app/schemas/product.py`):
- Inherits `ProductBase`: `name` (str, min_length=1), `description` (str|None), `price` (Decimal, gt=0), `stock` (int, ge=0, default=0), `is_active` (bool, default=True)

**ProductUpdate**:
- All fields optional: `name` (min_length=1), `description` (None), `price` (gt=0), `stock` (ge=0), `is_active` (bool)

**ProductRead** (response model):
- `id` (int), `name` (str), `description` (str|None), `price` (Decimal), `stock` (int), `is_active` (bool)
- Config: `from_attributes=True` (for SQLAlchemy ORM object serialization)

### SQLAlchemy Product Model (`backend/app/models/product.py`)

| Column | Type | Constraints |
|---|---|---|
| `id` | Integer | primary_key, autoincrement, index |
| `name` | String(255) | nullable=False |
| `description` | Text | nullable=True |
| `price` | Numeric(10,2) | nullable=False |
| `stock` | Integer | nullable=False, default=0 in `__init__` |
| `is_active` | Boolean | nullable=False, default=True in `__init__` |

### Existing Repository Functions

- `create_product(db, data: dict) -> Product`
- `get_product(db, product_id: int) -> Product | None`
- `list_products(db) -> list[Product]`
- `update_product(db, product_id: int, data: dict) -> Product | None`
- `delete_product(db, product_id: int) -> bool`

## 4. Required Technical Approach

### 4.1 Dependency Injection

Replace in-memory store with `get_db` dependency:

```python
from backend.app.db.session import get_db
from backend.app.repositories.product_repository import (
    create_product,
    get_product,
    list_products,
    update_product,
    delete_product,
)
```

Each route must accept `db: Session = Depends(get_db)` and pass `db` to repository functions.

### 4.2 SQLAlchemy Query Conversion

| In-memory pattern | DB equivalent |
|---|---|
| `_products[id]` | `get_product(db, id)` |
| `_products.values()` | `list_products(db)` |
| `_products.pop(id)` | `delete_product(db, id)` |
| `is_active` filter | `db.query(Product).filter(Product.is_active == is_active)` |
| `limit/offset` | `.limit(limit).offset(offset)` |

### 4.3 ID Generation

The current in-memory store auto-increments a counter (`_next_id`). With SQLAlchemy:

- Use database auto-increment (the `Product.id` column has `autoincrement=True`)
- Read `product.id` from the returned `Product` object after `create_product`
- Return `ProductRead` populated from the saved `Product` ORM object

### 4.4 Decimal Serialization

`ProductRead.price` is a `Decimal`. FastAPI with `orjson` or `json.dumps` may not serialize `Decimal` directly. Two options:

1. Add a `json_encoders` config to `ProductRead` to serialize `Decimal` as `float`
2. Add a validator or property on `ProductRead` that converts `price` to `float`

**Recommendation**: Use `json_encoders` on `ProductRead` model config:
```python
class ProductRead(ProductBase):
    id: int
    model_config = ConfigDict(from_attributes=True, json_encoders={Decimal: lambda v: float(v)})
```

### 4.5 SQLAlchemy → ProductRead Conversion

`ProductRead` has `from_attributes=True`, so it can be serialized directly from a `Product` ORM object:

```python
return ProductRead.model_validate(product)
```

Or construct directly:
```python
return ProductRead(
    id=product.id,
    name=product.name,
    description=product.description,
    price=float(product.price),
    stock=product.stock,
    is_active=product.is_active,
)
```

### 4.6 Response Model Behavior

Keep `response_model=ProductRead` on all routes to ensure:
- Field filtering (only defined fields are returned)
- Type coercion happens
- `Decimal` serialization applies

## 5. Test Strategy

### 5.1 Dependency Override

During route testing, override the `get_db` dependency to return an in-memory SQLite session:

```python
from unittest.mock import MagicMock
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

@pytest.fixture
def test_engine():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()

@pytest.fixture
def test_db(test_engine):
    session = Session(test_engine)
    yield session
    session.close()

@pytest.fixture
def override_get_db(test_db):
    from fastapi import Depends
    from backend.app.db.session import get_db

    def _get_db():
        yield test_db

    app.dependency_overrides[get_db] = _get_db
    yield
    app.dependency_overrides.clear()
```

### 5.2 Schema-Level Table Creation

Create tables before each test:

```python
@pytest.fixture(autouse=True)
def setup_tables(test_engine):
    Base.metadata.create_all(test_engine)
    yield
    Base.metadata.drop_all(test_engine)
```

### 5.3 Test Preservation and Addition

- **Do NOT break any existing `test_product_routes.py` tests.** All 11 existing product route tests must still pass.
- Add DB-backed route tests progressively as each route is migrated — one route per micro-task.
- **Do NOT use production `fake_commerce.db`.** Always use `sqlite:///:memory://` engines.
- **Do NOT use `sqlite:///./fake_commerce.db`** in tests — avoid leaving database files on disk.

### 5.4 Test Execution Command

```
python -m pytest backend/tests -q
```

All 116 tests (existing + new DB-backed route tests) must pass after each micro-task.

## 6. Proposed Future Microtasks

Break the migration into 8 small, test-gated sub-tasks:

### BE-007-A2 — Product Route DB Test Fixture Only

**Goal**: Create the reusable DB test fixture and migration test pattern without changing any routes yet.

**Scope**:
- Create `backend/tests/conftest.py` or `backend/tests/test_product_db_fixture.py`
- Add `test_engine`, `test_db`, and `override_get_db` fixtures
- Create one smoke test that calls a DB-backed product endpoint and verifies it works
- **Do NOT modify any route files yet.**

**Validation**: `python -m pytest backend/tests -q` → 118+ passed

---

### BE-007-A3 — Migrate POST /products to DB

**Goal**: Change `POST /products` to use `create_product` repository.

**Scope**:
- Add `Depends(get_db)` to `create_product` route
- Remove in-memory `_products[_next_id]` assignment
- Call `create_product(db, product.model_dump())`
- Return `ProductRead` from the persisted object
- Validate: `test_product_routes.py` POST tests still pass
- Add DB-backed POST test

**Validation**: All POST /products tests (in-memory + DB) pass.

---

### BE-007-A4 — Migrate GET /products/{product_id} to DB

**Goal**: Change `GET /products/{product_id}` to use `get_product` repository.

**Scope**:
- Add `Depends(get_db)` to route
- Replace `_products.get(product_id)` with `get_product(db, product_id)`
- Raise HTTPException(404) when result is None
- Validate: GET-by-ID tests pass

**Validation**: All GET /products/{id} tests pass.

---

### BE-007-A5 — Migrate GET /products List to DB (without filters first)

**Goal**: Change `GET /products` to use `list_products` repository. First pass without `is_active` filter.

**Scope**:
- Add `Depends(get_db)` to route
- Replace `list(_products.values())` with `list_products(db)`
- Handle `limit`/`offset` using SQLAlchemy `.limit()` and `.offset()`
- Validate: list tests pass (unfiltered)
- **Re-add `is_active` filter in next microtask**

**Validation**: All GET /products (unfiltered) tests pass.

---

### BE-007-A6 — Re-add is_active Filter and Pagination Against DB

**Goal**: Add `is_active` filtering and `limit`/`offset` pagination against SQLAlchemy.

**Scope**:
- Add `db.query(Product).filter(Product.is_active == is_active)` when `is_active is not None`
- Chain `.limit(limit).offset(offset)`
- Validate: `is_active` filter + pagination tests pass

**Validation**: All GET /products tests (with filters and pagination) pass.

---

### BE-007-A7 — Migrate PATCH /products/{product_id}

**Goal**: Change PATCH to use `update_product` repository.

**Scope**:
- Add `Depends(get_db)` to route
- Use `product.model_dump(exclude_unset=True)` for partial update data
- Call `update_product(db, product_id, update_data)`
- Handle None result with 404
- Validate: PATCH tests pass

**Validation**: All PATCH /products tests pass.

---

### BE-007-A8 — Migrate DELETE /products/{product_id}

**Goal**: Change DELETE to use `delete_product` repository.

**Scope**:
- Add `Depends(get_db)` to route
- Replace `_products.pop(product_id)` with `delete_product(db, product_id)`
- Handle False result with 404
- Validate: DELETE tests pass

**Validation**: All DELETE /products tests pass.

---

### BE-007-A9 — Remove In-Memory Product Store

**Goal**: Clean up the in-memory product storage code that is no longer used.

**Scope**:
- Remove `_products` dict and `_next_id` counter from `backend/app/routes/products.py`
- Remove `clear_store()` function from products
- Verify all product route tests still pass
- Verify `test_product_repository.py` and `test_db_session.py` still pass

**Validation**: All 116+ tests pass. No in-memory product store remains.

## 7. Risks

| Risk | Level | Mitigation |
|---|---|---|
| Breaking existing route tests | High | Migrate one endpoint at a time; run full test suite after each |
| Dependency override mistakes | Medium | Test fixture must correctly override `get_db` and clear overrides after each test |
| Session lifecycle issues (missing commit, premature close) | Medium | Repository functions handle `commit/refresh`; ensure test DB session stays open during request |
| Decimal serialization producing JSON errors | Medium | Use `json_encoders` on `ProductRead`; verify `price` serializes as float in API response |
| SQLite in-memory isolation between threads | Low | Single-threaded pytest; each test gets a dedicated in-memory engine |
| Keeping route behavior identical (status codes, error messages) | High | Verify every existing route test passes; compare HTTP responses |
| `ProductRead.from_attributes` coercion issues | Low | Use explicit `ProductRead.model_validate(product)` if automatic coercion fails |
| Numeric(10,2) precision loss on Decimal → float | Medium | Confirm `float(product.price)` preserves price display accuracy |

## 8. Recommended Immediate Next Task

**BE-007-A2** — Product route DB test fixture only.

Create the reusable DB test fixture pattern (in-memory SQLite engine, session factory, FastAPI dependency override) and validate it works with a smoke test. This must pass before any route code is changed.

---

**Plan created by**: Documentation/Planning worker (no-code cycle)
**Validation**: `python -m pytest backend/tests -q` → 116 passed
**Date**: Current cycle
