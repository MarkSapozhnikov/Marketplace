from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import psycopg2
from psycopg2.extras import RealDictCursor
import hashlib
import secrets

# Конфигурация подключения к БД
DB_CONFIG = {
    "dbname": "marketplace_dwh",
    "user": "mac",      
    "host": "localhost",
    "port": 5432,
}

app = FastAPI(
    title="Marketplace DWH API",
    description="API витрины данных интернет-площадки с авторизацией и CRUD",
    version="1.1.0"
)

# CORS – чтобы фронт (8080) мог ходить на API (8000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # для локальной разработки ok
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_connection():
    return psycopg2.connect(cursor_factory=RealDictCursor, **DB_CONFIG)


# ======= Простая система токенов (in-memory) =======

# В реальном проекте лучше использовать JWT и хранить сессии в Redis/БД.
# Для курсовой достаточно словаря в памяти процесса.
active_tokens = {}  # token -> user_id


def hash_password(password: str) -> str:
    # Для реального продакшена нужен bcrypt/argon2, здесь — упрощённо
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def authenticate_user(email: str, password: str):
    """
    Проверяет логин/пароль, возвращает user_id или None.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, password_hash FROM app_users WHERE email = %s", (email,))
    row = cur.fetchone()
    cur.close()
    conn.close()

    if not row:
        return None

    if row["password_hash"] != hash_password(password):
        return None

    return row["id"]


def get_current_user_id(x_auth_token: str = Header(..., alias="X-Auth-Token")) -> int:
    """
    Достаёт user_id по токену из заголовка X-Auth-Token.
    Если токен отсутствует или некорректен — 401.
    """
    if x_auth_token not in active_tokens:
        raise HTTPException(status_code=401, detail="Необходима авторизация")
    return active_tokens[x_auth_token]


# ======= Pydantic-модели =======

class RegisterInput(BaseModel):
    email: str
    password: str


class LoginInput(BaseModel):
    email: str
    password: str


class ProductInput(BaseModel):
    product_name: str
    category_name: str
    base_price: float


class ProductUpdateInput(BaseModel):
    product_name: Optional[str] = None
    category_name: Optional[str] = None
    base_price: Optional[float] = None


# ======= Эндпоинты: регистрация и авторизация =======

@app.post("/api/register")
def register_user(data: RegisterInput):
    """
    Регистрация нового пользователя (админа витрины).
    """
    conn = get_connection()
    cur = conn.cursor()

    # Проверяем, что такого email ещё нет
    cur.execute("SELECT id FROM app_users WHERE email = %s", (data.email,))
    if cur.fetchone():
        cur.close()
        conn.close()
        raise HTTPException(status_code=400, detail="Пользователь с таким email уже существует")

    password_hash = hash_password(data.password)

    cur.execute("""
        INSERT INTO app_users (email, password_hash)
        VALUES (%s, %s)
        RETURNING id;
    """, (data.email, password_hash))
    user_id = cur.fetchone()["id"]
    conn.commit()
    cur.close()
    conn.close()

    return {"status": "ok", "user_id": user_id}


@app.post("/api/login")
def login(data: LoginInput):
    """
    Авторизация: проверка логина и пароля, выдача токена.
    """
    user_id = authenticate_user(data.email, data.password)
    if not user_id:
        raise HTTPException(status_code=401, detail="Неверный email или пароль")

    # Генерируем случайный токен и запоминаем его в словаре
    token = secrets.token_hex(16)
    active_tokens[token] = user_id

    return {"status": "ok", "token": token}


# ======= ЭНДПОИНТЫ ВИТРИНЫ (аналитика) =======

@app.get("/api/summary")
def summary():
    """
    Общие показатели:
    - количество заказов
    - общая выручка
    - средний чек (по заказу)
    """
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(DISTINCT order_id) AS orders_count FROM fact_sales;")
    orders_count = cur.fetchone()["orders_count"]

    cur.execute("SELECT SUM(net_amount) AS total_revenue FROM fact_sales;")
    total_revenue = cur.fetchone()["total_revenue"] or 0

    avg_check = float(total_revenue) / orders_count if orders_count else 0.0

    cur.close()
    conn.close()
    return {
        "orders_count": orders_count,
        "total_revenue": float(total_revenue),
        "avg_check": avg_check
    }


@app.get("/api/revenue_by_category")
def revenue_by_category():
    """
    Выручка по категориям товаров
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT c.category_name,
               SUM(f.net_amount) AS revenue,
               SUM(f.quantity) AS total_quantity
        FROM fact_sales f
        JOIN dim_products p ON p.id = f.product_id
        JOIN dim_categories c ON c.id = p.category_id
        GROUP BY c.category_name
        ORDER BY revenue DESC;
    """)
    rows = cur.fetchall()
    cur.close()
    conn.close()

    return [
        {
            "category_name": row["category_name"],
            "revenue": float(row["revenue"]),
            "total_quantity": int(row["total_quantity"])
        }
        for row in rows
    ]


@app.get("/api/top_products")
def top_products(limit: int = 10):
    """
    Топ товаров по выручке (по умолчанию 10)
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT p.product_name,
               SUM(f.quantity) AS total_quantity,
               SUM(f.net_amount) AS revenue
        FROM fact_sales f
        JOIN dim_products p ON p.id = f.product_id
        GROUP BY p.product_name
        ORDER BY revenue DESC
        LIMIT %s;
    """, (limit,))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    return [
        {
            "product_name": row["product_name"],
            "total_quantity": int(row["total_quantity"]),
            "revenue": float(row["revenue"])
        }
        for row in rows
    ]


@app.get("/api/revenue_by_date")
def revenue_by_date():
    """
    Динамика выручки по дням
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT d.date_value,
               SUM(f.net_amount) AS revenue
        FROM fact_sales f
        JOIN dim_date d ON d.id = f.date_id
        GROUP BY d.date_value
        ORDER BY d.date_value;
    """)
    rows = cur.fetchall()
    cur.close()
    conn.close()

    return [
        {
            "date": row["date_value"].isoformat(),
            "revenue": float(row["revenue"])
        }
        for row in rows
    ]


# ======= CRUD ДЛЯ ТОВАРОВ =======

@app.get("/api/products")
def list_products():
    """
    Список всех товаров из измерения dim_products
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT p.id,
               p.product_name,
               p.base_price,
               c.category_name
        FROM dim_products p
        JOIN dim_categories c ON c.id = p.category_id
        ORDER BY p.id;
    """)
    rows = cur.fetchall()
    cur.close()
    conn.close()

    return [
        {
            "id": row["id"],
            "product_name": row["product_name"],
            "category_name": row["category_name"],
            "base_price": float(row["base_price"])
        }
        for row in rows
    ]


def get_or_create_category(conn, category_name: str) -> int:
    """
    Возвращает id категории. Если её нет — создаёт.
    """
    cur = conn.cursor()
    cur.execute("SELECT id FROM dim_categories WHERE category_name = %s", (category_name,))
    row = cur.fetchone()
    if row:
        cur.close()
        return row["id"]

    cur.execute("""
        INSERT INTO dim_categories (category_name)
        VALUES (%s)
        RETURNING id;
    """, (category_name,))
    new_id = cur.fetchone()["id"]
    conn.commit()
    cur.close()
    return new_id


@app.post("/api/products")
def create_product(data: ProductInput, user_id: int = Depends(get_current_user_id)):
    """
    Создание нового товара (только для авторизованных пользователей).
    """
    conn = get_connection()
    category_id = get_or_create_category(conn, data.category_name)

    cur = conn.cursor()
    cur.execute("""
        INSERT INTO dim_products (product_name, category_id, base_price)
        VALUES (%s, %s, %s)
        RETURNING id;
    """, (data.product_name, category_id, data.base_price))
    product_id = cur.fetchone()["id"]
    conn.commit()
    cur.close()
    conn.close()

    return {"status": "ok", "product_id": product_id}


@app.put("/api/products/{product_id}")
def update_product(product_id: int, data: ProductUpdateInput, user_id: int = Depends(get_current_user_id)):
    """
    Редактирование существующего товара.
    Можно менять название, категорию и цену.
    """
    conn = get_connection()
    cur = conn.cursor()

    # Проверяем, что товар существует
    cur.execute("SELECT id, category_id FROM dim_products WHERE id = %s", (product_id,))
    row = cur.fetchone()
    if not row:
        cur.close()
        conn.close()
        raise HTTPException(status_code=404, detail="Товар не найден")

    update_fields = []
    params = []

    if data.product_name is not None:
        update_fields.append("product_name = %s")
        params.append(data.product_name)

    if data.base_price is not None:
        update_fields.append("base_price = %s")
        params.append(data.base_price)

    if data.category_name is not None:
        category_id = get_or_create_category(conn, data.category_name)
        update_fields.append("category_id = %s")
        params.append(category_id)

    if not update_fields:
        cur.close()
        conn.close()
        return {"status": "no_changes"}

    params.append(product_id)

    query = """
        UPDATE dim_products
        SET {}
        WHERE id = %s;
    """.format(", ".join(update_fields))

    cur.execute(query, tuple(params))
    conn.commit()
    cur.close()
    conn.close()

    return {"status": "ok"}


@app.delete("/api/products/{product_id}")
def delete_product(product_id: int, user_id: int = Depends(get_current_user_id)):
    """
    Удаление товара.
    ВАЖНО: если по товару есть продажи в fact_sales, БД не даст его удалить
    из-за внешних ключей — это нормально и логично для витрины.
    """
    conn = get_connection()
    cur = conn.cursor()

    try:
        cur.execute("DELETE FROM dim_products WHERE id = %s;", (product_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Товар не найден")
        conn.commit()
    except psycopg2.Error as e:
        conn.rollback()
        # Скорее всего, нарушено ограничение внешнего ключа
        raise HTTPException(status_code=400, detail="Нельзя удалить товар, по которому есть продажи") from e
    finally:
        cur.close()
        conn.close()

    return {"status": "ok"}

