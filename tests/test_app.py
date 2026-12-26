from io import BytesIO
import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import Mock, call, patch

from PIL import Image

from app import (
    DatabaseConnection,
    create_app,
    normalize_legacy_sale_timestamps,
)


class BoutiqueAppTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-key",
            "DATABASE": str(root / "test.db"),
            "DATABASE_URL": "",
            "UPLOAD_FOLDER": str(root / "uploads"),
            "APP_TIMEZONE": "America/Mexico_City",
        })
        self.client = self.app.test_client()
        self.create_admin()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_postgres_adapter_translates_placeholders_and_sale_lock(self):
        connection = Mock()
        db = DatabaseConnection(connection, postgres=True)

        db.execute("SELECT id FROM users WHERE username = ?", ("maria",))
        db.execute(
            "SELECT id FROM sales WHERE sold_at LIKE ? OR sold_at LIKE ?",
            ("%+00:00", "%Z"),
        )
        db.execute("BEGIN IMMEDIATE")

        self.assertEqual(
            connection.execute.call_args_list,
            [
                call("SELECT id FROM users WHERE username = %s", ("maria",)),
                call(
                    "SELECT id FROM sales WHERE sold_at LIKE %s OR sold_at LIKE %s",
                    ("%+00:00", "%Z"),
                ),
                call("SELECT 1"),
            ],
        )

    def test_app_initializes_postgres_schema_from_database_url(self):
        root = Path(self.temp_dir.name)
        connection = Mock()
        connection.execute.return_value.fetchall.return_value = []
        with patch("app.psycopg.connect", return_value=connection):
            create_app({
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE": str(root / "unused.db"),
                "DATABASE_URL": "postgresql://test:secret@localhost/test",
                "UPLOAD_FOLDER": str(root / "uploads"),
            })

        statements = [
            call_args.args[0]
            for call_args in connection.execute.call_args_list
        ]
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS users" in sql for sql in statements))
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS sales" in sql for sql in statements))
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS cash_movements" in sql for sql in statements))
        self.assertTrue(any("ALTER TABLE products ADD COLUMN IF NOT EXISTS section" in sql for sql in statements))
        normalization_query = next(
            call_args
            for call_args in connection.execute.call_args_list
            if "WHERE sold_at LIKE" in call_args.args[0]
        )
        self.assertIn("%s", normalization_query.args[0])
        self.assertEqual(normalization_query.args[1], ("%+00:00", "%Z"))
        connection.commit.assert_called_once()
        connection.close.assert_called_once()

    def csrf(self, path):
        response = self.client.get(path)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match, f"No CSRF token in {path}")
        return match.group(1).decode()

    def create_admin(self):
        self.client.post("/setup", data={
            "csrf_token": self.csrf("/setup"),
            "display_name": "María Admin",
            "username": "maria",
            "password": "contrasena-segura",
        })
        self.login("maria", "contrasena-segura")

    def login(self, username, password):
        self.client.post("/login", data={
            "csrf_token": self.csrf("/login"),
            "username": username,
            "password": password,
        })

    def add_product(self):
        response = self.client.post("/products/new", data={
            "csrf_token": self.csrf("/products/new"),
            "name": "Blusa de prueba",
            "sku": "BL-001",
            "category": "Blusas",
            "section": "Dama",
            "brand": "ARABEYA",
            "color": "Rosa",
            "cost": "350.00",
            "price": "800.00",
            "size_names[]": ["CH", "M"],
            "size_quantities[]": ["2", "8"],
        })
        self.assertEqual(response.status_code, 302)

    def test_admin_can_create_product_and_low_stock_is_shown(self):
        self.add_product()

        response = self.client.get("/products")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Blusa de prueba", response.data)
        self.assertIn(b"$350.00", response.data)

        response = self.client.get("/")
        self.assertIn(b"Talla CH", response.data)
        self.assertIn(b"2 piezas", response.data)

    def test_theme_toggle_is_available_when_logged_in_and_on_login(self):
        response = self.client.get("/products")
        self.assertEqual(response.data.count(b"data-theme-toggle"), 3)

        self.client.post("/logout", data={"csrf_token": self.csrf("/")})
        response = self.client.get("/login")
        self.assertEqual(response.data.count(b"data-theme-toggle"), 2)
        self.assertIn(b"arabeya-theme", response.data)

    def test_cash_cut_uses_postgres_string_aggregation(self):
        from flask import g

        class Result:
            def __init__(self, one=None, many=None):
                self.one = one
                self.many = many or []

            def fetchone(self):
                return self.one

            def fetchall(self):
                return self.many

        sale_row = {
            "id": 1,
            "sold_at": "2026-01-15T04:07:00+00:00",
            "items": "Pijama vendido · M ×1",
            "cashier_name": "Prueba",
            "total": 20,
            "amount_received": 50,
            "change_given": 30,
        }

        class PostgresConnection:
            is_postgres = True

            def __init__(self):
                self.queries = []

            def execute(self, query, _parameters=()):
                self.queries.append(query)
                if "SELECT COUNT(*) AS count" in query:
                    return Result({
                        "count": 0, "total": 0, "received": 0, "change": 0,
                    })
                if "SUM(amount)" in query:
                    return Result({"total": 0})
                if "SELECT sales.*" in query:
                    return Result(many=[sale_row])
                return Result()

        database = PostgresConnection()
        with self.app.test_request_context("/cash-cut"):
            g.user = {"id": 1, "role": "admin", "display_name": "Prueba"}
            with patch("app.get_db", return_value=database):
                response = self.app.view_functions["cash_cut"]()
        body = response

        sales_query = next(query for query in database.queries if "SELECT sales.*" in query)
        self.assertIn("string_agg(", sales_query)
        self.assertIn("CAST(quantity AS TEXT)", sales_query)
        self.assertIn("22:07", body)
        self.assertIn("Pijama vendido · M ×1", body)
        self.assertNotIn("<built-in method items", body)

    def test_cash_cut_formats_time_as_24_hour_hours_and_minutes(self):
        with self.app.app_context():
            local_time = self.app.jinja_env.filters["local_time"]
            self.assertEqual(local_time("2026-01-15T09:31:59-06:00"), "09:31")

    def test_sales_checkout_shows_payment_confirmation_dialog(self):
        self.add_product()

        response = self.client.get("/sales")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="checkout-dialog"', response.data)
        self.assertIn(b'id="sale-total"', response.data)
        self.assertIn(b'name="amount_received"', response.data)
        self.assertIn(b'id="sale-change"', response.data)
        self.assertIn(b">Continuar al cobro", response.data)
        self.assertIn(b">Cobrar</button>", response.data)

    def test_cash_outflow_is_listed_and_deducted_from_expected_cash(self):
        self.add_product()
        sale_response = self.client.post("/sales", data={
            "csrf_token": self.csrf("/sales"),
            "product_ids[]": ["1"],
            "sizes[]": ["M"],
            "quantities[]": ["1"],
            "prices[]": ["100"],
            "amount_received": "100",
        }, follow_redirects=True)
        self.assertIn("1 × Blusa de prueba (M)".encode(), sale_response.data)

        invalid_response = self.client.post("/cash-movements", data={
            "csrf_token": self.csrf("/cash-cut"),
            "description": "Compra de Fabuloso",
            "amount": "0",
        }, follow_redirects=True)
        self.assertIn("Ingresa un monto válido mayor que cero".encode(), invalid_response.data)
        self.assertIn(b"$0.00", invalid_response.data)

        cash_cut = self.client.post("/cash-movements", data={
            "csrf_token": self.csrf("/cash-cut"),
            "description": "Compra de Fabuloso",
            "amount": "150.00",
        }, follow_redirects=True)
        self.assertEqual(cash_cut.status_code, 200)
        self.assertIn("Blusa de prueba · M ×1".encode(), cash_cut.data)
        self.assertIn("Compra de Fabuloso".encode(), cash_cut.data)
        self.assertIn(b"$100.00", cash_cut.data)
        self.assertIn(b"$150.00", cash_cut.data)
        self.assertIn(b"$-50.00", cash_cut.data)

    def test_employee_can_remove_own_test_sale_and_outflow(self):
        response = self.client.post("/products/new", data={
            "csrf_token": self.csrf("/products/new"),
            "name": "Pijama de prueba",
            "sku": "PJ-TEST",
            "category": "Pijamas",
            "section": "Dama",
            "cost": "100",
            "price": "250",
            "size_names[]": ["Unitalla"],
            "size_quantities[]": ["3"],
        })
        self.assertEqual(response.status_code, 302)
        response = self.client.post("/team/new", data={
            "csrf_token": self.csrf("/team/new"),
            "display_name": "Ana Empleada",
            "username": "ana",
            "password": "clave-de-ana",
        })
        self.assertEqual(response.status_code, 302)

        self.client.post("/logout", data={"csrf_token": self.csrf("/")})
        self.login("ana", "clave-de-ana")
        response = self.client.post("/sales", data={
            "csrf_token": self.csrf("/sales"),
            "product_ids[]": ["1"],
            "sizes[]": ["Unitalla"],
            "quantities[]": ["1"],
            "prices[]": ["250"],
            "amount_received": "250",
        })
        self.assertEqual(response.status_code, 302)
        response = self.client.post("/cash-movements", data={
            "csrf_token": self.csrf("/cash-cut"),
            "description": "Compra de Fabuloso",
            "amount": "150",
        })
        self.assertEqual(response.status_code, 302)

        cash_cut = self.client.get("/cash-cut")
        self.assertIn(b"Eliminar venta", cash_cut.data)
        self.assertIn(b"Eliminar salida", cash_cut.data)
        self.assertIn(b"$100.00", cash_cut.data)

        self.client.post("/logout", data={"csrf_token": self.csrf("/")})
        self.login("maria", "contrasena-segura")
        response = self.client.post("/team/new", data={
            "csrf_token": self.csrf("/team/new"),
            "display_name": "Beto Empleado",
            "username": "beto",
            "password": "clave-de-beto",
        })
        self.assertEqual(response.status_code, 302)
        self.client.post("/logout", data={"csrf_token": self.csrf("/")})
        self.login("beto", "clave-de-beto")
        self.assertEqual(
            self.client.post(
                "/sales/1/delete",
                data={"csrf_token": self.csrf("/cash-cut")},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/cash-movements/1/delete",
                data={"csrf_token": self.csrf("/cash-cut")},
            ).status_code,
            403,
        )

        self.client.post("/logout", data={"csrf_token": self.csrf("/")})
        self.login("ana", "clave-de-ana")
        response = self.client.post("/sales/1/delete", data={
            "csrf_token": self.csrf("/cash-cut"),
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            from app import get_db

            product = get_db().execute(
                "SELECT sizes FROM products WHERE id = 1"
            ).fetchone()
        self.assertEqual(json.loads(product["sizes"])["Unitalla"], 3)

        response = self.client.post("/cash-movements/1/delete", data={
            "csrf_token": self.csrf("/cash-cut"),
        })
        self.assertEqual(response.status_code, 302)
        cash_cut = self.client.get("/cash-cut")
        self.assertIn(b"Sin ventas registradas", cash_cut.data)
        self.assertIn(b"Sin salidas de efectivo", cash_cut.data)

    def test_legacy_utc_sale_timestamps_are_migrated_to_app_timezone(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE sales (id INTEGER PRIMARY KEY, sale_date TEXT, sold_at TEXT)"
        )
        connection.execute(
            "INSERT INTO sales VALUES (1, '2026-01-15', '2026-01-15T04:07:00+00:00')"
        )
        database = DatabaseConnection(connection)

        normalize_legacy_sale_timestamps(
            database, ZoneInfo("America/Mexico_City")
        )
        sale = database.execute(
            "SELECT sale_date, sold_at FROM sales WHERE id = 1"
        ).fetchone()

        self.assertEqual(sale["sale_date"], "2026-01-14")
        self.assertEqual(sale["sold_at"], "2026-01-14T22:07:00-06:00")
        connection.close()

    def test_pijamas_can_be_assigned_to_a_section_and_filtered(self):
        response = self.client.post("/products/new", data={
            "csrf_token": self.csrf("/products/new"),
            "name": "Pijama infantil",
            "sku": "PJ-NINA",
            "category": "Pijamas",
            "section": "Niña",
            "cost": "250",
            "price": "500",
            "size_names[]": ["6"],
            "size_quantities[]": ["4"],
        })
        self.assertEqual(response.status_code, 302)

        response = self.client.get("/products?section=Niña")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Pijama infantil".encode(), response.data)
        self.assertIn("Pijamas".encode(), response.data)
        self.assertIn("Niña".encode(), response.data)

        response = self.client.get("/products?section=Caballero")
        self.assertNotIn("Pijama infantil".encode(), response.data)

    def test_nino_and_accessories_are_available_as_sections(self):
        for name, sku, category, section in (
            ("Playera infantil", "NINO-001", "Playeras", "Niño"),
            ("Bolsa pequeña", "ACC-001", "Accesorios", "Accesorios"),
        ):
            response = self.client.post("/products/new", data={
                "csrf_token": self.csrf("/products/new"),
                "name": name,
                "sku": sku,
                "category": category,
                "section": section,
                "cost": "100",
                "price": "200",
                "size_names[]": ["Unitalla"],
                "size_quantities[]": ["2"],
            })
            self.assertEqual(response.status_code, 302)

        for section, product_name in (
            ("Niño", "Playera infantil"),
            ("Accesorios", "Bolsa pequeña"),
        ):
            response = self.client.get(f"/products?section={section}")
            self.assertEqual(response.status_code, 200)
            self.assertIn(product_name.encode(), response.data)

        form = self.client.get("/products/new")
        self.assertIn(b">Ni\xc3\xb1o</option>", form.data)
        self.assertIn(b">Accesorios</option>", form.data)

    def test_multi_item_sale_updates_stock_and_daily_cash_cut(self):
        self.add_product()
        response = self.client.post("/products/new", data={
            "csrf_token": self.csrf("/products/new"),
            "name": "Pijama de prueba",
            "sku": "PJ-001",
            "category": "Pijamas",
            "section": "Niña",
            "cost": "200",
            "price": "500",
            "size_names[]": ["6"],
            "size_quantities[]": ["4"],
        })
        self.assertEqual(response.status_code, 302)

        response = self.client.post("/sales", data={
            "csrf_token": self.csrf("/sales"),
            "product_ids[]": ["1", "2"],
            "sizes[]": ["M", "6"],
            "quantities[]": ["5", "2"],
            "prices[]": ["700", "400"],
            "amount_received": "5000",
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Total: $4300.00", response.data)
        self.assertIn(b"Cambio: $700.00", response.data)

        product_list = self.client.get("/products")
        self.assertIn(b"M <b>3</b>", product_list.data)
        self.assertIn(b"6 <b>2</b>", product_list.data)
        dashboard = self.client.get("/")
        self.assertIn(b"3 piezas", dashboard.data)

        cash_cut = self.client.get("/cash-cut")
        self.assertEqual(cash_cut.status_code, 200)
        self.assertIn(b"$4300.00", cash_cut.data)
        self.assertIn(b"$5000.00", cash_cut.data)
        self.assertIn(b"$700.00", cash_cut.data)
        self.assertIn(b"Pijama de prueba", cash_cut.data)

    def test_invalid_sale_does_not_change_stock_or_cash_cut(self):
        self.add_product()
        token = self.csrf("/sales")
        for quantity, price, paid in (("9", "800", "9999"), ("1", "800", "1")):
            response = self.client.post("/sales", data={
                "csrf_token": token,
                "product_ids[]": ["1"],
                "sizes[]": ["M"],
                "quantities[]": [quantity],
                "prices[]": [price],
                "amount_received": paid,
            })
            self.assertEqual(response.status_code, 200)

        product_list = self.client.get("/products")
        self.assertIn(b"M <b>8</b>", product_list.data)
        cash_cut = self.client.get("/cash-cut")
        self.assertIn(b"Sin ventas registradas", cash_cut.data)
        self.assertIn(b"$0.00", cash_cut.data)

    def test_non_finite_prices_are_rejected(self):
        response = self.client.post("/products/new", data={
            "csrf_token": self.csrf("/products/new"),
            "name": "Precio inválido",
            "sku": "BAD-001",
            "category": "Blusas",
            "section": "Dama",
            "cost": "1",
            "price": "NaN",
            "size_names[]": ["M"],
            "size_quantities[]": ["1"],
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Los precios deben ser n", response.data)
        self.assertEqual(self.client.get("/products").status_code, 200)
        self.assertNotIn(b"Precio inv", self.client.get("/products").data)

    def test_product_photo_is_served_from_configured_storage(self):
        image_bytes = BytesIO()
        Image.new("RGB", (4, 4), "pink").save(image_bytes, format="PNG")
        image_bytes.seek(0)
        response = self.client.post("/products/new", data={
            "csrf_token": self.csrf("/products/new"),
            "name": "Blusa con foto",
            "sku": "BL-PHOTO",
            "category": "Blusas",
            "section": "Dama",
            "cost": "10",
            "price": "20",
            "size_names[]": ["M"],
            "size_quantities[]": ["1"],
            "photo": (image_bytes, "blusa.png"),
        }, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 302)

        with self.app.app_context():
            from flask import current_app
            import sqlite3

            db = sqlite3.connect(current_app.config["DATABASE"])
            photo = db.execute(
                "SELECT photo FROM products WHERE sku = 'BL-PHOTO'"
            ).fetchone()[0]
            db.close()
            stored_image = Path(current_app.config["UPLOAD_FOLDER"]) / Path(photo).name
        self.assertTrue(stored_image.is_file())
        response = self.client.get(f"/uploads/{stored_image.name}")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data.startswith(b"RIFF"))
        response.close()

    def test_deployed_first_run_requires_bootstrap_token(self):
        root = Path(self.temp_dir.name)
        guarded_app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-key",
            "DATABASE": str(root / "guarded.db"),
            "DATABASE_URL": "",
            "UPLOAD_FOLDER": str(root / "guarded-uploads"),
            "BOOTSTRAP_TOKEN": "initial-secret-code",
        })
        client = guarded_app.test_client()
        response = client.get("/setup")
        self.assertIn("Código inicial de instalación".encode(), response.data)
        token = re.search(
            rb'name="csrf_token" value="([^"]+)"', response.data
        ).group(1).decode()
        response = client.post("/setup", data={
            "csrf_token": token,
            "display_name": "Intento externo",
            "username": "intruso",
            "password": "contrasena-segura",
            "setup_token": "incorrecto",
        })
        self.assertIn("El código inicial no es correcto".encode(), response.data)
        with guarded_app.app_context():
            import sqlite3

            db = sqlite3.connect(guarded_app.config["DATABASE"])
            user_count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            db.close()
        self.assertEqual(user_count, 0)

    def test_employee_can_edit_and_delete_products_without_access_to_cost(self):
        self.add_product()
        response = self.client.post("/team/new", data={
            "csrf_token": self.csrf("/team/new"),
            "display_name": "Ana Empleada",
            "username": "ana",
            "password": "clave-de-ana",
        })
        self.assertEqual(response.status_code, 302)

        self.client.post("/logout", data={"csrf_token": self.csrf("/")})
        self.login("ana", "clave-de-ana")

        response = self.client.get("/products")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Blusa de prueba", response.data)
        self.assertNotIn(b"$350.00", response.data)
        self.assertIn(b"Editar", response.data)
        self.assertIn(b"Eliminar", response.data)

        edit_form = self.client.get("/products/1/edit")
        self.assertEqual(edit_form.status_code, 200)
        self.assertNotIn(b'name="cost"', edit_form.data)
        response = self.client.post("/products/1/edit", data={
            "csrf_token": self.csrf("/products/1/edit"),
            "name": "Blusa corregida",
            "sku": "BL-001",
            "category": "Blusas",
            "section": "Dama",
            "brand": "ARABEYA",
            "color": "Rosa",
            "cost": "1.00",
            "price": "850.00",
            "size_names[]": ["CH", "M"],
            "size_quantities[]": ["2", "7"],
        })
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            from app import get_db

            product = get_db().execute(
                "SELECT name, cost, price, sizes FROM products WHERE id = 1"
            ).fetchone()
        self.assertEqual(product["name"], "Blusa corregida")
        self.assertEqual(product["cost"], 350)
        self.assertEqual(product["price"], 850)
        self.assertEqual(json.loads(product["sizes"])["M"], 7)

        response = self.client.post("/sales", data={
            "csrf_token": self.csrf("/sales"),
            "product_ids[]": ["1"],
            "sizes[]": ["M"],
            "quantities[]": ["1"],
            "prices[]": ["850.00"],
            "amount_received": "850.00",
        })
        self.assertEqual(response.status_code, 302)

        response = self.client.post("/products/1/delete", data={
            "csrf_token": self.csrf("/products"),
        })
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(b"Blusa corregida", self.client.get("/products").data)
        self.assertIn(
            "Blusa corregida".encode(), self.client.get("/cash-cut").data
        )
        self.assertEqual(self.client.get("/products/new").status_code, 403)
        self.assertEqual(self.client.get("/team").status_code, 403)


if __name__ == "__main__":
    unittest.main()
