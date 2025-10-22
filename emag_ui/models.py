from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    code: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    contact_info: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    products: Mapped[List["Product"]] = relationship("Product", back_populates="supplier", cascade="all, delete")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "code": self.code,
            "contact_info": self.contact_info,
        }


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("supplier_id", "supplier_sku", name="uq_supplier_sku"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # eMAG product/offer id
    supplier_id: Mapped[int] = mapped_column(Integer, ForeignKey("suppliers.id"), nullable=False, index=True)
    supplier_tag: Mapped[str] = mapped_column(String(128), nullable=False)
    supplier_sku: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    category_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    brand: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    part_number: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    vat_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    sale_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    min_sale_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    max_sale_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    warranty: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    handling_time: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    supplier_lead_time: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    ean_list: Mapped[Optional[List[str]]] = mapped_column(JSON, nullable=True)
    images: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    stock_available: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    stock_synced: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)

    raw_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    supplier: Mapped["Supplier"] = relationship("Supplier", back_populates="products")

    def has_stock_change(self) -> bool:
        return (self.stock_available or []) != (self.stock_synced or [])

    def to_dict(self, include_payload: bool = False) -> Dict[str, Any]:
        data = {
            "id": self.id,
            "supplier_id": self.supplier_id,
            "supplier_tag": self.supplier_tag,
            "supplier_sku": self.supplier_sku,
            "category_id": self.category_id,
            "name": self.name,
            "brand": self.brand,
            "part_number": self.part_number,
            "vat_id": self.vat_id,
            "status": self.status,
            "sale_price": self.sale_price,
            "min_sale_price": self.min_sale_price,
            "max_sale_price": self.max_sale_price,
            "handling_time": self.handling_time,
            "supplier_lead_time": self.supplier_lead_time,
            "stock_available": self.stock_available,
            "stock_synced": self.stock_synced,
            "has_stock_change": self.has_stock_change(),
        }
        if include_payload:
            data["raw_payload"] = self.raw_payload
        return data
