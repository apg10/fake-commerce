"""Products API routes with DB-backed storage."""

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.repositories.product_repository import (
    create_product as _repo_create_product,
    delete_product as _repo_delete_product,
    get_product as _repo_get_product,
    list_products as _repo_list_products,
    update_product as _repo_update_product,
)
from backend.app.schemas import ProductCreate, ProductRead, ProductUpdate
from backend.app.models.product import Product


router = APIRouter(tags=["products"])


def clear_store(db: Session = None):
    """Clear all products from DB. Accepts an optional db to use (or None)."""
    if db is None:
        return
    db.query(Product).delete()
    db.commit()


@router.post("/products", response_model=ProductRead, status_code=201)
def create_product_route(
    product: ProductCreate = Body(...), db: Session = Depends(get_db)
) -> ProductRead:
    saved = _repo_create_product(db, product.model_dump(exclude_unset=True))
    return ProductRead.model_validate(saved)


@router.get("/products", response_model=list[ProductRead])
def list_products_endpoint(
    is_active: bool | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    if is_active is False:
        products = _repo_list_products(db, is_active=False)
    elif is_active is True:
        products = _repo_list_products(db, is_active=True)
    else:
        products = _repo_list_products(db)

    result = products[offset : offset + limit]
    return [ProductRead.model_validate(p) for p in result]


@router.get("/products/{product_id}", response_model=ProductRead)
def get_product_by_id(product_id: int, db: Session = Depends(get_db)):
    product = _repo_get_product(db, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return ProductRead.model_validate(product)


@router.patch("/products/{product_id}", response_model=ProductRead)
def update_product_endpoint(
    product_id: int,
    update: ProductUpdate = Body(...),
    db: Session = Depends(get_db),
):
    product = _repo_get_product(db, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    update_data = update.model_dump(exclude_unset=True)
    product = _repo_update_product(db, product_id, update_data)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return ProductRead.model_validate(product)


@router.delete("/products/{product_id}", status_code=204)
def delete_product_endpoint(product_id: int, db: Session = Depends(get_db)):
    deleted = _repo_delete_product(db, product_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Product not found")
