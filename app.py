import json
import math
import os
import secrets
import sqlite3
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    send_from_directory,
    request,
    session,
    url_for,
)
from PIL import Image, UnidentifiedImageError
from werkzeug.security import check_password_hash, generate_password_hash


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'employee')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    sku TEXT NOT NULL UNIQUE COLLATE NOCASE,
    category TEXT NOT NULL,
    section TEXT NOT NULL DEFAULT '',
    brand TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    cost REAL NOT NULL CHECK (cost >= 0),
    price REAL NOT NULL CHECK (price >= 0),
    photo TEXT NOT NULL DEFAULT '',
    sizes TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_date TEXT NOT NULL,
    sold_at TEXT NOT NULL,
    total REAL NOT NULL CHECK (total >= 0),
    amount_received REAL NOT NULL CHECK (amount_received >= total),
    change_given REAL NOT NULL CHECK (change_given >= 0),
    cashier_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sale_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    product_id INTEGER NOT NULL,
    product_name TEXT NOT NULL,
    sku TEXT NOT NULL,
    size TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price REAL NOT NULL CHECK (unit_price >= 0),
    line_total REAL NOT NULL CHECK (line_total >= 0)
);
"""

ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
LOW_STOCK_LIMIT = 3


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)
    secret_path = Path(app.instance_path) / "secret.key"
    if not secret_path.exists():
        secret_path.write_text(secrets.token_hex(32), encoding="utf-8")

    app.config.from_mapping(
        SECRET_KEY=(
            os.environ.get("SECRET_KEY")
            or secret_path.read_text(encoding="utf-8").strip()
        ),
        DATABASE=os.environ.get(
            "ARABEYA_DATABASE", str(Path(app.instance_path) / "boutique.db")
        ),
        UPLOAD_FOLDER=os.environ.get(
            "ARABEYA_UPLOAD_FOLDER", str(Path(app.static_folder) / "uploads")
        ),
        BOOTSTRAP_TOKEN=os.environ.get("BOOTSTRAP_TOKEN", ""),
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
    )
    if test_config:
        app.config.update(test_config)

    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    with app.app_context():
        db = sqlite3.connect(app.config["DATABASE"])
        db.executescript(SCHEMA)
        product_columns = {
            row[1] for row in db.execute("PRAGMA table_info(products)").fetchall()
        }
        if "section" not in product_columns:
            db.execute(
                "ALTER TABLE products ADD COLUMN section TEXT NOT NULL DEFAULT ''"
            )
        db.commit()
        db.close()

    @app.before_request
    def protect_post_requests():
        if request.method == "POST":
            submitted = request.form.get("csrf_token", "")
            expected = session.get("_csrf_token", "")
            if not expected or not secrets.compare_digest(submitted, expected):
                abort(400, description="La sesión del formulario venció. Intenta de nuevo.")

    @app.before_request
    def load_logged_in_user():
        user_id = session.get("user_id")
        g.user = get_db().execute(
            "SELECT id, username, display_name, role FROM users WHERE id = ?",
            (user_id,),
        ).fetchone() if user_id else None

    @app.context_processor
    def inject_template_values():
        def csrf_token():
            if "_csrf_token" not in session:
                session["_csrf_token"] = secrets.token_urlsafe(32)
            return session["_csrf_token"]

        def product_photo_url(photo):
            return url_for("uploaded_file", filename=Path(photo).name)

        return {
            "csrf_token": csrf_token,
            "low_stock_limit": LOW_STOCK_LIMIT,
            "product_photo_url": product_photo_url,
        }

    @app.template_filter("from_json")
    def from_json(value):
        return json.loads(value)

    @app.teardown_appcontext
    def close_db(_error=None):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def login_required(view):
        @wraps(view)
        def wrapped_view(**kwargs):
            if g.user is None:
                return redirect(url_for("login"))
            return view(**kwargs)

        return wrapped_view

    def admin_required(view):
        @wraps(view)
        def wrapped_view(**kwargs):
            if g.user is None:
                return redirect(url_for("login"))
            if g.user["role"] != "admin":
                abort(403)
            return view(**kwargs)

        return wrapped_view

    def is_first_run():
        return get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    @app.get("/uploads/<path:filename>")
    @login_required
    def uploaded_file(filename):
        return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

    def parse_product_form(existing_photo=""):
        name = request.form.get("name", "").strip()
        sku = request.form.get("sku", "").strip()
        category = request.form.get("category", "").strip()
        section = request.form.get("section", "").strip()
        brand = request.form.get("brand", "").strip()
        color = request.form.get("color", "").strip()
        errors = []

        if not name or not sku or not category or not section:
            errors.append("Nombre, código/SKU, categoría y sección son obligatorios.")
        if section not in ("Dama", "Caballero", "Niña"):
            errors.append("La sección debe ser Dama, Caballero o Niña.")

        try:
            cost = float(request.form.get("cost", ""))
            price = float(request.form.get("price", ""))
            if not math.isfinite(cost) or not math.isfinite(price) or cost < 0 or price < 0:
                raise ValueError
        except ValueError:
            cost = price = 0
            errors.append("Los precios deben ser números iguales o mayores que cero.")

        sizes = {}
        size_names = request.form.getlist("size_names[]")
        quantities = request.form.getlist("size_quantities[]")
        if not size_names or len(size_names) != len(quantities):
            errors.append("Agrega al menos una talla y su existencia.")
        for size, quantity in zip(size_names, quantities):
            size = size.strip()
            try:
                quantity = int(quantity)
                if quantity < 0 or not size:
                    raise ValueError
            except ValueError:
                errors.append("Cada talla necesita un nombre y una existencia entera no negativa.")
                continue
            if size in sizes:
                errors.append(f"La talla {size} está repetida.")
                continue
            sizes[size] = quantity

        photo = existing_photo
        image = request.files.get("photo")
        if image and image.filename and not errors:
            try:
                image.stream.seek(0)
                with Image.open(image.stream) as opened:
                    if opened.format not in ALLOWED_IMAGE_FORMATS:
                        raise ValueError("Usa una imagen JPG, PNG o WEBP.")
                    opened.verify()
                image.stream.seek(0)
                with Image.open(image.stream) as opened:
                    opened.thumbnail((1600, 1600))
                    has_alpha = opened.mode in ("RGBA", "LA")
                    converted = opened.convert("RGBA" if has_alpha else "RGB")
                    filename = f"{uuid.uuid4().hex}.webp"
                    destination = Path(app.config["UPLOAD_FOLDER"]) / filename
                    converted.save(destination, "WEBP", quality=86)
                    photo = f"uploads/{filename}"
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
                errors.append("No se pudo leer la foto. Usa una imagen JPG, PNG o WEBP válida.")
            except ValueError as exc:
                errors.append(str(exc))

        return {
            "name": name,
            "sku": sku,
            "category": category,
            "section": section,
            "brand": brand,
            "color": color,
            "cost": cost,
            "price": price,
            "photo": photo,
            "sizes": sizes,
        }, errors

    @app.route("/")
    @login_required
    def dashboard():
        db = get_db()
        products = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        today = date.today().isoformat()
        sales_summary = db.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(total), 0) AS total "
            "FROM sales WHERE sale_date = ?",
            (today,),
        ).fetchone()
        low_stock = db.execute(
            "SELECT id, name, sku, sizes FROM products ORDER BY name"
        ).fetchall()
        alerts = []
        for product in low_stock:
            sizes = json.loads(product["sizes"])
            for size, quantity in sizes.items():
                if quantity <= LOW_STOCK_LIMIT:
                    alerts.append(
                        {"name": product["name"], "sku": product["sku"],
                         "size": size, "quantity": quantity}
                    )
        return render_template(
            "dashboard.html", product_count=products, low_stock=alerts[:8],
            alert_count=len(alerts), today_sales=sales_summary["count"],
            today_total=sales_summary["total"]
        )

    @app.route("/setup", methods=("GET", "POST"))
    def setup():
        if not is_first_run():
            return redirect(url_for("login"))
        if request.method == "POST":
            display_name = request.form.get("display_name", "").strip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            setup_token = request.form.get("setup_token", "")
            if app.config["BOOTSTRAP_TOKEN"] and not secrets.compare_digest(
                setup_token, app.config["BOOTSTRAP_TOKEN"]
            ):
                flash("El código inicial no es correcto. Revisa la configuración del alojamiento.", "error")
            elif not display_name or not username or len(password) < 8:
                flash("Completa todos los campos y usa una contraseña de al menos 8 caracteres.", "error")
            else:
                db = get_db()
                db.execute(
                    "INSERT INTO users (username, display_name, password_hash, role) "
                    "VALUES (?, ?, ?, 'admin')",
                    (username, display_name, generate_password_hash(password)),
                )
                db.commit()
                flash("Cuenta de administradora creada. Ya puedes iniciar sesión.", "success")
                return redirect(url_for("login"))
        return render_template(
            "setup.html",
            bootstrap_token_required=bool(app.config["BOOTSTRAP_TOKEN"]),
        )

    @app.route("/login", methods=("GET", "POST"))
    def login():
        if g.user:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = get_db().execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()
            if user is None or not check_password_hash(user["password_hash"], password):
                flash("Usuario o contraseña incorrectos.", "error")
            else:
                session.clear()
                session["user_id"] = user["id"]
                return redirect(url_for("dashboard"))
        return render_template("login.html", first_run=is_first_run())

    @app.post("/logout")
    @login_required
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/products")
    @login_required
    def products():
        query = request.args.get("q", "").strip()
        section = request.args.get("section", "").strip()
        db = get_db()
        fields = (
            "id, name, sku, category, section, brand, color, price, photo, sizes"
            if g.user["role"] == "employee" else "*"
        )
        if query and section:
            pattern = f"%{query}%"
            rows = db.execute(
                f"SELECT {fields} FROM products WHERE section = ? AND "
                "(name LIKE ? OR sku LIKE ? OR category LIKE ? OR brand LIKE ?) "
                "ORDER BY name",
                (section, pattern, pattern, pattern, pattern),
            ).fetchall()
        elif query:
            pattern = f"%{query}%"
            rows = db.execute(
                f"SELECT {fields} FROM products WHERE name LIKE ? OR sku LIKE ? OR category LIKE ? "
                "OR brand LIKE ? ORDER BY name",
                (pattern, pattern, pattern, pattern),
            ).fetchall()
        elif section:
            rows = db.execute(
                f"SELECT {fields} FROM products WHERE section = ? ORDER BY name",
                (section,),
            ).fetchall()
        else:
            rows = db.execute(f"SELECT {fields} FROM products ORDER BY name").fetchall()
        return render_template(
            "products.html", products=rows, query=query, selected_section=section
        )

    @app.route("/sales", methods=("GET", "POST"))
    @login_required
    def sales():
        db = get_db()
        if request.method == "POST":
            product_ids = request.form.getlist("product_ids[]")
            sizes = request.form.getlist("sizes[]")
            quantities = request.form.getlist("quantities[]")
            prices = request.form.getlist("prices[]")
            errors = []
            if not product_ids or not (
                len(product_ids) == len(sizes) == len(quantities) == len(prices)
            ):
                errors.append("Agrega al menos un producto completo a la venta.")

            try:
                amount_received = Decimal(request.form.get("amount_received", ""))
                if not amount_received.is_finite() or amount_received < 0:
                    raise InvalidOperation
                amount_received = amount_received.quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            except InvalidOperation:
                amount_received = None
                errors.append("Ingresa un monto válido recibido del cliente.")

            items = []
            total = Decimal("0.00")
            seen_variants = set()
            transaction_started = False
            if not errors:
                db.execute("BEGIN IMMEDIATE")
                transaction_started = True
                for product_id_value, size, quantity_value, price_value in zip(
                    product_ids, sizes, quantities, prices
                ):
                    try:
                        product_id = int(product_id_value)
                        quantity = int(quantity_value)
                        unit_price = Decimal(price_value)
                        if (
                            quantity <= 0
                            or not unit_price.is_finite()
                            or unit_price < 0
                        ):
                            raise ValueError
                        unit_price = unit_price.quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                    except (ValueError, InvalidOperation):
                        errors.append("Revisa las cantidades y precios de la venta.")
                        continue

                    product = db.execute(
                        "SELECT id, name, sku, sizes FROM products WHERE id = ?",
                        (product_id,),
                    ).fetchone()
                    if product is None:
                        errors.append("Uno de los productos seleccionados ya no existe.")
                        continue

                    inventory = json.loads(product["sizes"])
                    if size not in inventory:
                        errors.append(
                            f"La talla seleccionada ya no está disponible para {product['name']}."
                        )
                        continue

                    variant = (product_id, size)
                    if variant in seen_variants:
                        errors.append(
                            "No repitas el mismo producto y talla en varias líneas."
                        )
                        continue
                    seen_variants.add(variant)
                    available = inventory[size]
                    if quantity > available:
                        errors.append(
                            f"Stock insuficiente para {product['name']} talla {size}; "
                            f"disponibles: {available}."
                        )
                        continue

                    line_total = (unit_price * quantity).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                    total += line_total
                    items.append({
                        "product": product,
                        "inventory": inventory,
                        "size": size,
                        "quantity": quantity,
                        "unit_price": unit_price,
                        "line_total": line_total,
                    })

                if amount_received is not None and amount_received < total:
                    errors.append("El pago recibido no cubre el total de la venta.")

            if errors:
                if transaction_started:
                    db.rollback()
                for error in errors:
                    flash(error, "error")
            else:
                change_given = (amount_received - total).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                db.execute(
                    "INSERT INTO sales "
                    "(sale_date, sold_at, total, amount_received, change_given, cashier_name) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        date.today().isoformat(),
                        datetime.now().astimezone().isoformat(timespec="seconds"),
                        float(total),
                        float(amount_received),
                        float(change_given),
                        g.user["display_name"],
                    ),
                )
                sale_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
                for item in items:
                    db.execute(
                        "INSERT INTO sale_items "
                        "(sale_id, product_id, product_name, sku, size, quantity, "
                        "unit_price, line_total) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            sale_id,
                            item["product"]["id"],
                            item["product"]["name"],
                            item["product"]["sku"],
                            item["size"],
                            item["quantity"],
                            float(item["unit_price"]),
                            float(item["line_total"]),
                        ),
                    )
                    item["inventory"][item["size"]] -= item["quantity"]
                    db.execute(
                        "UPDATE products SET sizes = ? WHERE id = ?",
                        (
                            json.dumps(item["inventory"], ensure_ascii=False),
                            item["product"]["id"],
                        ),
                    )
                db.commit()
                flash(
                    f"Venta registrada. Total: ${total:.2f} · "
                    f"Cambio: ${change_given:.2f}.",
                    "success",
                )
                return redirect(url_for("sales"))

        product_rows = db.execute(
            "SELECT id, name, sku, category, section, price, sizes "
            "FROM products ORDER BY name"
        ).fetchall()
        return render_template("sales.html", products=product_rows)

    @app.get("/cash-cut")
    @login_required
    def cash_cut():
        selected_date = request.args.get("date", date.today().isoformat())
        try:
            selected_date = date.fromisoformat(selected_date).isoformat()
        except ValueError:
            abort(400, description="La fecha del corte no es válida.")

        db = get_db()
        summary = db.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(total), 0) AS total, "
            "COALESCE(SUM(amount_received), 0) AS received, "
            "COALESCE(SUM(change_given), 0) AS change "
            "FROM sales WHERE sale_date = ?",
            (selected_date,),
        ).fetchone()
        sale_rows = db.execute(
            "SELECT sales.*, "
            "(SELECT group_concat(product_name || ' · ' || size || ' ×' || quantity, ', ') "
            "FROM sale_items WHERE sale_id = sales.id) AS items "
            "FROM sales WHERE sale_date = ? ORDER BY sold_at DESC, id DESC",
            (selected_date,),
        ).fetchall()
        return render_template(
            "cash_cut.html", selected_date=selected_date,
            summary=summary, sales=sale_rows,
        )

    @app.route("/products/new", methods=("GET", "POST"))
    @admin_required
    def product_new():
        if request.method == "POST":
            values, errors = parse_product_form()
            if not errors:
                try:
                    db = get_db()
                    db.execute(
                        "INSERT INTO products "
                        "(name, sku, category, section, brand, color, cost, price, photo, sizes) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (values["name"], values["sku"], values["category"], values["section"], values["brand"],
                         values["color"], values["cost"], values["price"], values["photo"],
                         json.dumps(values["sizes"])),
                    )
                    db.commit()
                    flash("Producto agregado correctamente.", "success")
                    return redirect(url_for("products"))
                except sqlite3.IntegrityError:
                    errors.append("Ese código/SKU ya está asignado a otro producto.")
            for error in errors:
                flash(error, "error")
            return render_template("product_form.html", product=values)
        return render_template("product_form.html", product=None)

    @app.route("/products/<int:product_id>/edit", methods=("GET", "POST"))
    @admin_required
    def product_edit(product_id):
        product = get_db().execute(
            "SELECT * FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if product is None:
            abort(404)
        if request.method == "POST":
            values, errors = parse_product_form(product["photo"])
            if not errors:
                try:
                    db = get_db()
                    db.execute(
                        "UPDATE products SET name=?, sku=?, category=?, section=?, brand=?, color=?, "
                        "cost=?, price=?, photo=?, sizes=? WHERE id=?",
                        (values["name"], values["sku"], values["category"], values["section"], values["brand"],
                         values["color"], values["cost"], values["price"], values["photo"],
                         json.dumps(values["sizes"]), product_id),
                    )
                    db.commit()
                    if values["photo"] != product["photo"]:
                        remove_uploaded_photo(product["photo"], app.config["UPLOAD_FOLDER"])
                    flash("Producto actualizado correctamente.", "success")
                    return redirect(url_for("products"))
                except sqlite3.IntegrityError:
                    errors.append("Ese código/SKU ya está asignado a otro producto.")
            for error in errors:
                flash(error, "error")
            product = dict(product)
            product.update(values)
        else:
            product = dict(product)
            product["sizes"] = json.loads(product["sizes"])
        return render_template("product_form.html", product=product)

    @app.post("/products/<int:product_id>/delete")
    @admin_required
    def product_delete(product_id):
        db = get_db()
        product = db.execute(
            "SELECT photo FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if product is None:
            abort(404)
        db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        db.commit()
        remove_uploaded_photo(product["photo"], app.config["UPLOAD_FOLDER"])
        flash("Producto eliminado.", "success")
        return redirect(url_for("products"))

    @app.route("/team")
    @admin_required
    def team():
        users = get_db().execute(
            "SELECT id, username, display_name, created_at FROM users "
            "WHERE role = 'employee' ORDER BY display_name"
        ).fetchall()
        return render_template("team.html", users=users)

    @app.route("/team/new", methods=("GET", "POST"))
    @admin_required
    def team_new():
        if request.method == "POST":
            display_name = request.form.get("display_name", "").strip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not display_name or not username or len(password) < 8:
                flash("Completa todos los campos y usa una contraseña de al menos 8 caracteres.", "error")
            else:
                try:
                    db = get_db()
                    db.execute(
                        "INSERT INTO users (username, display_name, password_hash, role) "
                        "VALUES (?, ?, ?, 'employee')",
                        (username, display_name, generate_password_hash(password)),
                    )
                    db.commit()
                    flash("Cuenta de empleada creada.", "success")
                    return redirect(url_for("team"))
                except sqlite3.IntegrityError:
                    flash("Ese nombre de usuario ya está en uso.", "error")
        return render_template("user_form.html")

    @app.post("/team/<int:user_id>/delete")
    @admin_required
    def team_delete(user_id):
        db = get_db()
        cursor = db.execute(
            "DELETE FROM users WHERE id = ? AND role = 'employee'", (user_id,)
        )
        if cursor.rowcount == 0:
            abort(404)
        db.commit()
        flash("Cuenta de empleada eliminada.", "success")
        return redirect(url_for("team"))

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("error.html", code=403, message="No tienes permiso para realizar esta acción."), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("error.html", code=404, message="No encontramos lo que buscas."), 404

    return app


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


def remove_uploaded_photo(photo, upload_folder):
    if photo and photo.startswith("uploads/"):
        path = Path(upload_folder) / Path(photo).name
        if path.is_file():
            path.unlink()


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
