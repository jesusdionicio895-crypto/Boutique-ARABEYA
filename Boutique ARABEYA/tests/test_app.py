from io import BytesIO
import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app import create_app


class BoutiqueAppTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-key",
            "DATABASE": str(root / "test.db"),
            "UPLOAD_FOLDER": str(root / "uploads"),
        })
        self.client = self.app.test_client()
        self.create_admin()

    def tearDown(self):
        self.temp_dir.cleanup()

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

    def test_non_finite_prices_are_rejected(self):
        response = self.client.post("/products/new", data={
            "csrf_token": self.csrf("/products/new"),
            "name": "Precio inválido",
            "sku": "BAD-001",
            "category": "Blusas",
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

    def test_employee_cannot_see_cost_or_change_inventory(self):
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
        self.assertNotIn(b"Editar", response.data)
        self.assertEqual(self.client.get("/products/new").status_code, 403)
        self.assertEqual(self.client.get("/team").status_code, 403)
        self.assertEqual(
            self.client.post(
                "/products/1/delete",
                data={"csrf_token": self.csrf("/products")},
            ).status_code,
            403,
        )


if __name__ == "__main__":
    unittest.main()
