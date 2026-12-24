# ARABEYA · Administración de boutique

Aplicación local para administrar el acceso del equipo, el catálogo de productos, las ventas y el corte diario de caja de una boutique de ropa.

## Requisitos

- Windows 10 u 11
- Python 3.10 o posterior
- Conexión a internet durante la instalación de las dependencias

## Instalar y abrir

1. Descarga o descomprime esta carpeta en tu computadora.
2. Abre **PowerShell** dentro de la carpeta `Boutique ARABEYA`.
   - En el Explorador de archivos, abre la carpeta, haz clic en la barra de dirección, escribe `powershell` y presiona Enter.
3. (Recomendado) Crea un entorno aislado para la aplicación:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   Si PowerShell bloquea la activación, puedes abrir una nueva ventana de PowerShell y ejecutar los siguientes comandos usando `.\.venv\Scripts\python.exe` en lugar de `python`.

4. Instala los componentes necesarios:

   ```powershell
   python -m pip install -r requirements.txt
   ```

5. Inicia la aplicación:

   ```powershell
   python app.py
   ```

6. Abre **http://127.0.0.1:5000** en tu navegador. La primera vez, elige tu nombre, usuario y contraseña de administradora. Usa una contraseña de al menos 8 caracteres.
7. Para detener la aplicación, vuelve a PowerShell y presiona **Ctrl+C**. Para abrirla otro día, activa el entorno virtual y repite los pasos 5 y 6.

## Uso de esta etapa

### Administradora

- Usa el botón de tema para alternar entre modo claro y oscuro; la preferencia se guarda en el navegador.
- En **Productos → Agregar producto**, captura nombre, SKU único, categoría, marca, color, costo, precio de venta, foto y existencias por talla.
- Las secciones disponibles son **Dama**, **Caballero**, **Niña**, **Niño** y **Accesorios**.
- Puedes agregar tantas tallas como necesites; por ejemplo CH, M, G o 24, 26, 28. Una existencia igual a cero es válida.
- Edita los productos desde el catálogo. Elimina un producto solo desde el botón **Eliminar**.
- Las alertas del resumen consideran bajas las tallas con 3 piezas o menos.
- En **Mi equipo**, crea cuentas de empleadas. Cada una tiene su propio usuario y contraseña.
- En **Ventas**, agrega uno o varios productos y sus tallas. Puedes ajustar el precio unitario para esa venta, indicar cuánto pagó el cliente y revisar el cambio antes de cobrar. La confirmación muestra los productos vendidos; la venta descuenta las piezas del inventario y se guarda en el historial.
- En **Corte de caja**, consulta las ventas y sus productos por fecha. Registra gastos o retiros de efectivo (por ejemplo, Fabuloso) con su concepto e importe; se muestran por separado y se descuentan de las ventas netas para calcular el efectivo esperado en caja. La administradora puede eliminar cualquier venta o salida; una empleada solo puede eliminar sus propios registros. Al eliminar una venta, sus piezas regresan al inventario. No incluye fondo inicial ni métodos de pago distintos al efectivo.

### Empleada

- Inicia sesión con los datos que le compartió la administradora.
- Puede registrar ventas, consultar el inventario, modificar o eliminar productos existentes y revisar el corte de caja. Puede eliminar sus propias ventas o salidas; las piezas de una venta eliminada regresan al inventario. Las ventas anteriores se conservan aunque se elimine un producto.
- No puede ver los costos de compra, agregar productos nuevos ni crear/eliminar cuentas.

## Datos y privacidad

Sin `DATABASE_URL`, la información se guarda en `instance/boutique.db` en esta computadora. Las fotos se guardan en `static/uploads`. La aplicación crea una clave local en `instance/secret.key` y guarda las contraseñas como hashes; no publiques ni compartas la carpeta `instance`.

Esta versión escucha solo en la propia computadora (`127.0.0.1`) y no está publicada en internet. Para usarla en varias computadoras se requiere una configuración de servidor segura.

## Conectar una base de datos Neon

La aplicación usa SQLite localmente. Para usar PostgreSQL en Neon:

1. Crea un proyecto en Neon y copia la cadena de conexión PostgreSQL (incluye `sslmode=require`; puedes usar la URL pooled).
2. En Render, abre el servicio `arabeya-boutique`, entra a **Environment** y agrega `DATABASE_URL` con la cadena de conexión. Guárdala como variable secreta y nunca la escribas en el código ni la subas a GitHub.
3. Guarda los cambios en Render para que vuelva a desplegar. Al iniciar, la aplicación crea las tablas que necesita en Neon.
4. Si la base de Neon está vacía, visita `/setup` para crear la cuenta administradora y vuelve a capturar tus productos y cuentas de empleadas. La base SQLite de esta computadora y cualquier base anterior de Render no se copian automáticamente; esta aplicación no incluye una herramienta de importación.

Neon conserva los datos de productos, existencias, usuarios y ventas. Las fotos siguen guardándose como archivos en `static/uploads`, por lo que necesitan almacenamiento persistente independiente en Render.
La hora y la fecha de las ventas usan `APP_TIMEZONE` (por defecto `America/Mexico_City`); en Render el archivo `render.yaml` configura esa zona para el corte diario.

## Publicar una demo en internet

Esta aplicación usa Flask. Los archivos de `templates` son plantillas que Flask combina con los datos y las rutas de Python; no deben renombrarse a `index.html`. GitHub puede guardar el código, pero GitHub Pages no ejecuta Flask. Para que el inicio de sesión, el inventario y las fotos funcionen en internet, usa un servicio que ejecute Python, como Render.

El archivo `render.yaml` configura el servicio de Render, pero no lo publica automáticamente. Para desplegar con la opción gratuita:

1. Sube el proyecto a un repositorio de GitHub. El archivo `.gitignore` excluye el entorno `.venv`, los datos locales de `instance` y las fotos locales. No subas esos datos ni contraseñas.
2. En Render, crea un **Blueprint** y conecta el repositorio de GitHub. Render leerá `render.yaml` y mostrará los recursos y el costo antes de crearlos.
3. Cuando termine el despliegue, abre la URL que Render asignó y visita `/setup` para crear la primera cuenta administradora. El código de configuración inicial está en la variable `BOOTSTRAP_TOKEN` del panel de Render; mantenlo privado.

Sin `DATABASE_URL`, Render usa SQLite en el disco temporal gratuito y los datos pueden borrarse al reiniciar o desplegar. Configura Neon para conservar la base de datos. Las fotos aún requieren almacenamiento persistente y esta versión no incluye copias de seguridad automáticas; no cargues datos personales ni uses la demo para ventas reales.

## Etapas propuestas

1. **Acceso e inventario** — implementado en esta versión.
2. **Punto de venta** — carrito, tallas, precio por venta, cobro en efectivo, cambio y descuento de existencias; todavía no genera ticket.
3. **Caja** — resumen diario de ventas implementado; apertura, movimientos, cierre y diferencias pendientes.
4. **Reportes** — ventas, productos, ganancias, inventario, gráficas y exportaciones.
