from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app import db


class OrderIn(BaseModel):
    item: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0, le=1000)


class OrderOut(OrderIn):
    id: int
    status: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.conn = db.connect()
    db.init_db(app.state.conn)
    yield
    app.state.conn.close()


app = FastAPI(title="orders-api", version="1.0.0", lifespan=lifespan)


def _row_to_order(row) -> OrderOut:
    return OrderOut(id=row["id"], item=row["item"], quantity=row["quantity"], status=row["status"])


@app.get("/healthz")
def healthz():
    app.state.conn.execute("SELECT 1").fetchone()
    return {"status": "ok"}


@app.post("/orders", status_code=201, response_model=OrderOut)
def create_order(order: OrderIn):
    with db.transaction(app.state.conn) as conn:
        row = conn.execute(
            db.param("INSERT INTO orders (item, quantity) VALUES (?, ?) RETURNING id"),
            (order.item, order.quantity),
        ).fetchone()
        new_id = row["id"]
        row = conn.execute(db.param("SELECT * FROM orders WHERE id = ?"), (new_id,)).fetchone()
    return _row_to_order(row)


@app.get("/orders", response_model=list[OrderOut])
def list_orders():
    rows = app.state.conn.execute("SELECT * FROM orders ORDER BY id").fetchall()
    return [_row_to_order(r) for r in rows]


@app.get("/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: int):
    row = app.state.conn.execute(db.param("SELECT * FROM orders WHERE id = ?"), (order_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="order not found")
    return _row_to_order(row)
