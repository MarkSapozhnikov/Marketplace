-- Схема витрины данных интернет-площадки

-- На всякий случай очищаем старые таблицы
DROP TABLE IF EXISTS fact_sales CASCADE;
DROP TABLE IF EXISTS dim_date CASCADE;
DROP TABLE IF EXISTS dim_products CASCADE;
DROP TABLE IF EXISTS dim_categories CASCADE;
DROP TABLE IF EXISTS dim_customers CASCADE;

-- Измерение дат
CREATE TABLE dim_date (
    id SERIAL PRIMARY KEY,
    date_value DATE NOT NULL,
    day INT NOT NULL,
    month INT NOT NULL,
    year INT NOT NULL
);

-- Измерение категорий
CREATE TABLE dim_categories (
    id SERIAL PRIMARY KEY,
    category_name TEXT NOT NULL
);

-- Измерение товаров
CREATE TABLE dim_products (
    id SERIAL PRIMARY KEY,
    product_name TEXT NOT NULL,
    category_id INT NOT NULL REFERENCES dim_categories(id),
    base_price NUMERIC(12,2) NOT NULL
);

-- Измерение клиентов
CREATE TABLE dim_customers (
    id SERIAL PRIMARY KEY,
    external_id INT NOT NULL,       -- ID клиента в операционной системе
    full_name TEXT NOT NULL,
    email TEXT NOT NULL,
    registration_date DATE NOT NULL
);

-- Таблица фактов продаж
CREATE TABLE fact_sales (
    id SERIAL PRIMARY KEY,
    date_id INT NOT NULL REFERENCES dim_date(id),
    product_id INT NOT NULL REFERENCES dim_products(id),
    customer_id INT NOT NULL REFERENCES dim_customers(id),
    order_id INT NOT NULL,          -- ID заказа в операционной системе
    quantity INT NOT NULL,
    gross_amount NUMERIC(12,2) NOT NULL,  -- сумма без скидки
    discount_amount NUMERIC(12,2) NOT NULL, -- размер скидки
    net_amount NUMERIC(12,2) NOT NULL      -- сумма с учётом скидки
);

-- Индексы для ускорения аналитики
CREATE INDEX idx_fact_sales_date ON fact_sales(date_id);
CREATE INDEX idx_fact_sales_product ON fact_sales(product_id);
CREATE INDEX idx_fact_sales_customer ON fact_sales(customer_id);

