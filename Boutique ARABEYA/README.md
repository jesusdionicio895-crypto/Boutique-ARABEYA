# ARABEYA · Administración de boutique

Aplicación local para administrar el acceso del equipo y el catálogo de productos de una boutique de ropa. Esta primera etapa incluye inicio de sesión, roles, fotos y existencias por talla. Las ventas, los cortes de caja y los reportes se incorporarán en etapas posteriores.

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

- En **Productos → Agregar producto**, captura nombre, SKU único, categoría, marca, color, costo, precio de venta, foto y existencias por talla.
- Puedes agregar tantas tallas como necesites; por ejemplo CH, M, G o 24, 26, 28. Una existencia igual a cero es válida.
- Edita los productos desde el catálogo. Elimina un producto solo desde el botón **Eliminar**.
- Las alertas del resumen consideran bajas las tallas con 3 piezas o menos.
- En **Mi equipo**, crea cuentas de empleadas. Cada una tiene su propio usuario y contraseña.

### Empleada

- Inicia sesión con los datos que le compartió la administradora.
- En esta etapa puede consultar y buscar productos y existencias.
- No puede acceder a costos, administrar productos ni crear/eliminar cuentas. Sus permisos para ventas y cortes estarán disponibles cuando se implemente esa etapa.

## Datos y privacidad

La información se guarda en `instance/boutique.db` en esta computadora. Las fotos se guardan en `static/uploads`. La aplicación crea una clave local en `instance/secret.key` y guarda las contraseñas como hashes; no publiques ni compartas la carpeta `instance`.

Esta versión escucha solo en la propia computadora (`127.0.0.1`) y no está publicada en internet. Para usarla en varias computadoras se requiere una configuración de servidor segura.

## Preparación para compartir una demo

El archivo `render.yaml` es una configuración local; no publica la aplicación ni crea cuentas o servicios. Este proyecto no se ha subido a GitHub ni a un alojamiento externo.

Antes de compartirlo por internet, usa solo productos ficticios y una cuenta temporal. Esta primera etapa todavía no incluye ventas, pagos, cortes de caja ni copias de seguridad automáticas; no cargues datos personales ni uses la demo para ventas reales. Verifica también el costo y la privacidad del alojamiento que elijas.

## Etapas propuestas

1. **Acceso e inventario** — implementado en esta versión.
2. **Punto de venta** — búsqueda, tallas, descuentos, cobro, existencias y ticket.
3. **Caja** — apertura, movimientos, cierre, diferencias y responsable.
4. **Reportes** — ventas, productos, ganancias, inventario, gráficas y exportaciones.
