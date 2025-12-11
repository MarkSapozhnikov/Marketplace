import pandas as pd
import psycopg2
from dateutil import parser

# подключения к PostgreSQL
DB_CONFIG = {
    "dbname": "marketplace_dwh",
    "user": "mac",          
    "host": "localhost",
    "port": 5432,
}

def get_connection():
    return psycopg2.connect(**DB_CONFIG)

def load_source_data():
    customers = pd.read_csv("etl/source_customers.csv")
    products = pd.read_csv("etl/source_products.csv")
    orders = pd.read_csv("etl/source_orders.csv")
    order_items = pd.read_csv("etl/source_order_items.csv")
    return customers, products, orders, order_items

def load_dim_customers(conn, customers_df):
    cur = conn.cursor()
    for _, row in customers_df.iterrows():
        cur.execute("""
            INSERT INTO dim_customers (external_id, full_name, email, registration_date)
            VALUES (%s, %s, %s, %s)
            RETURNING id;
        """, (
            int(row["customer_id"]),
            row["full_name"],
            row["email"],
            row["registration_date"]
        ))
    conn.commit()
    cur.close()

def get_or_create_dim_date(conn, date_value):
    cur = conn.cursor()
    cur.execute("SELECT id FROM dim_date WHERE date_value = %s", (date_value,))
    res = cur.fetchone()
    if res:
        cur.close()
        return res[0]

    dt = parser.parse(str(date_value)).date()
    cur.execute("""
        INSERT INTO dim_date (date_value, day, month, year)
        VALUES (%s, %s, %s, %s)
        RETURNING id;
    """, (dt, dt.day, dt.month, dt.year))
    new_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    return new_id

def load_dim_categories_and_products(conn, products_df):
    cur = conn.cursor()

    # Категории
    category_map = {}  # category_name -> id
    for category_name in products_df["category_name"].unique():
        cur.execute("""
            INSERT INTO dim_categories (category_name)
            VALUES (%s)
            RETURNING id;
        """, (category_name,))
        cat_id = cur.fetchone()[0]
        category_map[category_name] = cat_id

    # Товары
    product_map = {}   # source product_id -> dim_products.id
    for _, row in products_df.iterrows():
        cat_id = category_map[row["category_name"]]
        cur.execute("""
            INSERT INTO dim_products (product_name, category_id, base_price)
            VALUES (%s, %s, %s)
            RETURNING id;
        """, (
            row["product_name"],
            cat_id,
            float(row["base_price"])
        ))
        prod_dim_id = cur.fetchone()[0]
        product_map[int(row["product_id"])] = prod_dim_id

    conn.commit()
    cur.close()
    return product_map

def build_dim_customer_map(conn):
    cur = conn.cursor()
    cur.execute("SELECT id, external_id FROM dim_customers;")
    rows = cur.fetchall()
    cur.close()
    return {ext_id: dim_id for dim_id, ext_id in rows}

def load_fact_sales(conn, orders_df, order_items_df, product_map, customer_map):
    cur = conn.cursor()

    # Объединим заказы и позиции по order_id
    merged = order_items_df.merge(orders_df, on="order_id", how="left")

    # Для простоты распределяем скидку по строкам пропорционально сумме
    for order_id, group in merged.groupby("order_id"):
        # скидка по заказу
        order_discount = float(group["discount_total"].iloc[0])

        # Считаем сумму без скидки по заказу
        group = group.copy()
        group["quantity"] = group["quantity"].astype(float)
        group["price_per_unit"] = group["price_per_unit"].astype(float)
        group["line_gross"] = group["quantity"] * group["price_per_unit"]
        total_gross = float(group["line_gross"].sum())

        for _, row in group.iterrows():
            order_datetime = parser.parse(row["order_datetime"])
            date_id = get_or_create_dim_date(conn, order_datetime.date())

            src_prod_id = int(row["product_id"])
            product_id = product_map[src_prod_id]

            src_customer_id = int(row["customer_id"])
            customer_id = customer_map[src_customer_id]

            quantity = int(row["quantity"])
            line_gross = float(row["line_gross"])

            # Пропорциональная доля скидки
            if total_gross > 0:
                line_discount = float(order_discount) * (line_gross / total_gross)
            else:
                line_discount = 0.0

            net_amount = float(line_gross - line_discount)

            cur.execute("""
                INSERT INTO fact_sales (
                    date_id, product_id, customer_id,
                    order_id, quantity,
                    gross_amount, discount_amount, net_amount
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
            """, (
                int(date_id),
                int(product_id),
                int(customer_id),
                int(order_id),
                quantity,
                line_gross,
                line_discount,
                net_amount
            ))

    conn.commit()
    cur.close()

def main():
    customers_df, products_df, orders_df, order_items_df = load_source_data()

    conn = get_connection()

    # Очистим таблицы витрины перед загрузкой (на случай перезапуска)
    with conn.cursor() as cur:
        cur.execute("TRUNCATE fact_sales RESTART IDENTITY;")
        cur.execute("TRUNCATE dim_products RESTART IDENTITY CASCADE;")
        cur.execute("TRUNCATE dim_categories RESTART IDENTITY CASCADE;")
        cur.execute("TRUNCATE dim_customers RESTART IDENTITY CASCADE;")
        cur.execute("TRUNCATE dim_date RESTART IDENTITY CASCADE;")
    conn.commit()

    load_dim_customers(conn, customers_df)
    product_map = load_dim_categories_and_products(conn, products_df)
    customer_map = build_dim_customer_map(conn)
    load_fact_sales(conn, orders_df, order_items_df, product_map, customer_map)

    conn.close()
    print("ETL завершён, витрина данных заполнена.")

if __name__ == "__main__":
    main()

