from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import (
    BigInteger, String, Text, DECIMAL, Integer, DateTime, ForeignKey, Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.models.base import Base


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        Index("idx_products_category_status", "category_id", "status"),
        Index("idx_products_price", "price"),
        Index("idx_products_created_at", "created_at"),
        Index("idx_products_sales_count", "sales_count"),
        Index("idx_products_search", "category_id", "status", "price", "avg_rating"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    discount_price: Mapped[Decimal | None] = mapped_column(
        DECIMAL(12, 2), nullable=True
    )
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("categories.id"), nullable=False
    )
    brand_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("brands.id"), nullable=False
    )
    seller_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sellers.id"), nullable=False
    )
    avg_rating: Mapped[Decimal] = mapped_column(
        DECIMAL(3, 2), nullable=False, default=Decimal("0.00")
    )
    review_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sales_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    category: Mapped["Category"] = relationship(back_populates="products")
    brand: Mapped["Brand"] = relationship(back_populates="products")
    seller: Mapped["Seller"] = relationship(back_populates="products")
    options: Mapped[list["ProductOption"]] = relationship(back_populates="product")
    reviews: Mapped[list["Review"]] = relationship(back_populates="product")
