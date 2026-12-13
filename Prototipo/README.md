# ProducApp — prototipo de gestión de empaque

Prototipo basado en los requisitos preliminares y el diseño de `Trabajo-de-Grado-Entrega-3.docx`, con la interfaz de `ProducApp.html` como referencia. No contiene usuarios ni datos operativos precargados.

## Requisitos

- Python 3.10 o superior, Node.js y npm.
- PostgreSQL y una base de datos vacía accesible por un usuario propio de la aplicación.

## Preparación en PowerShell

Desde esta carpeta:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm install
$env:DESARROLLO = '1'
$env:BD_NOMBRE = 'producapp'
$env:BD_USUARIO = 'producapp'
$env:BD_SERVIDOR = 'localhost'
$env:BD_PUERTO = '5432'
.\.venv\Scripts\python.exe configurar_postgres.py
```

El último comando solicita localmente el usuario y la contraseña del administrador de PostgreSQL, y crea una base y un usuario nuevos sin privilegios de superusuario. También solicita una contraseña para ese usuario. Si ya existe la base o el usuario, no los modifica: use otros nombres en `BD_NOMBRE` y `BD_USUARIO` o consulte al administrador. No comparta contraseñas en el chat ni las guarde en el repositorio.

En la misma terminal, proporcione de forma oculta la contraseña creada para el usuario de la aplicación y ejecute las migraciones:

```powershell
$segura = Read-Host "Contraseña de PostgreSQL para ProducApp" -AsSecureString
$puntero = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($segura)
try { $env:BD_CLAVE = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($puntero) }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($puntero) }
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py crear_administrador
.\.venv\Scripts\python.exe manage.py runserver
```

El comando interactivo solicita el usuario, nombre y contraseña del primer administrador de la aplicación. Después, este crea los usuarios de Empaque, Producción y Calidad. Abrir `http://127.0.0.1:8000/`. Las variables de PowerShell deben configurarse en cada nueva terminal. Al finalizar, retire la contraseña de esa sesión con `Remove-Item Env:\BD_CLAVE`.

El modo de desarrollo no proporciona HTTPS y es solo para uso local. Para otro entorno, definir una `CLAVE_DJANGO` secreta, `SERVIDORES_PERMITIDOS`, las credenciales de PostgreSQL y configurar Nginx con TLS 1.2 o superior y Gunicorn; no habilitar `DESARROLLO`. Preparar el servicio de archivos estáticos con `collectstatic` y configurar `STATIC_ROOT` para el despliegue. Los PDF se almacenan en `documentos_privados` y se sirven mediante una ruta autenticada.

## Operación

1. Empaque o Calidad registra el mapa y una versión en borrador con su PDF, motivo y medidas.
2. Calidad publica la versión. La versión anterior queda obsoleta y el historial se conserva.
3. Empaque o Producción registra el pedido y sus líneas; Empaque registra un lote y crea el borrador de carta desde la línea.
4. Empaque revisa la carta, la guarda y la emite. La carta queda asociada a la versión utilizada y puede descargarse en PDF o anularse.
5. Producción, Calidad y Administración consultan auditoría; solo Administración gestiona usuarios.

### Pantallas, búsqueda e importación

La navegación muestra las funciones autorizadas para cada rol. En **Base de datos** se pueden buscar y filtrar líneas de pedido; Empaque y Producción pueden crear o editar pedidos que todavía no tengan cartas. En **Buscar mapas** se filtra por referencia, cliente o estado de versión. En **Lotes**, Empaque puede crear, buscar y editar agrupaciones; no se puede retirar un registro utilizado en una carta. En **Carta de producción** se buscan cartas por lote, pedido o referencia y se previsualiza el borrador guardado. **Formulario Troquelado** crea un mapa y su primera versión en borrador, que debe publicar Calidad.

Para importar, Empaque o Producción selecciona en **Cargar archivo** un CSV UTF-8, XLS, XLSX o PDF desde cualquier ubicación e indica el número real del pedido. La tabla debe incluir las columnas `LOTE`, `REF`, `NOMBRE DEL MUEBLE`, `CANT.`, `CLIENTE`, `TURNO` y `FECHA DE ENTREGA`. Se admite un solo pedido por archivo: todas las filas deben tener el mismo cliente y fecha, con lotes y referencias no repetidos y mapas activos previamente registrados cuyo nombre coincida. Se rechazan fórmulas en XLSX y PDF escaneados o sin tabla de texto reconocible. Si hay errores, no se guarda ninguna fila. Los formatos de fecha admitidos son `dd/mm/aaaa`, `aaaa-mm-dd` y `dd-mm-aaaa`.

### Actualizar una instalación existente

Antes de actualizar, haga y compruebe un respaldo de PostgreSQL **y de los documentos privados**. Detenga el servidor; en una terminal situada en esta carpeta y con `BD_CLAVE` configurada para la base correcta, instale los requisitos y aplique las migraciones:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver
```

La actualización agrega campos opcionales a los datos existentes. Los lotes antiguos pueden aparecer sin estado ni registros asociados; complételos con información real. No se han aplicado migraciones a su base automáticamente.

La matriz de roles de la tabla 16 prevalece para el historial. Por solicitud del usuario se aplican los cálculos del HTML usando el largo y ancho de tapa y una pestaña capturada por separado. El alto y las medidas de la base se conservan sin identificarlos con la pestaña. Estos cálculos deben validarse con los responsables del proceso antes de utilizarlos operativamente.

La carta emitida se guarda como PDF privado con la distribución de tapa, base y cuadros de verificación del HTML. Turno, número de cajas, observaciones e imagen se pueden agregar al borrador; si no se registran, quedan vacíos. Cartas emitidas antes de esta actualización no tienen un PDF original almacenado y no se regeneran, para no presentar un documento nuevo como el original.

## Respaldos cifrados

Las copias se guardan en la carpeta `Respaldo BD Empaque` de la raíz del repositorio y están excluidas de Git. **Esa ubicación está en el mismo equipo: no cumple el requisito de almacenamiento externo.** Copie las copias cifradas a otro dispositivo o servidor y verifique su recuperación. El equipo y la sesión de Windows deben estar activos para ejecutar la tarea a las 20:00; compruebe el resultado y configure supervisión externa antes del uso productivo.

Primero genere las claves. La contraseña de la clave privada se solicita sin mostrarla. La siguiente ubicación es local y solo sirve para la configuración inicial: mueva o copie la clave privada a un dispositivo externo seguro, separado de las copias, y no la guarde en el repositorio. Sin la clave privada y su contraseña no se puede recuperar ninguna copia.

```powershell
New-Item -ItemType Directory -Force -Path "$env:LOCALAPPDATA\ProducApp" | Out-Null
.\.venv\Scripts\python.exe respaldo.py generar-claves --publica "$env:LOCALAPPDATA\ProducApp\clave-publica.pem" --privada "$env:LOCALAPPDATA\ProducApp\clave-privada.pem"
```

Para registrar la tarea diaria, ejecute lo siguiente con la misma cuenta de Windows que mantendrá la sesión abierta. Solicita la contraseña de la base y la protege con DPAPI para esa cuenta; no sobrescribe una tarea o configuración previas. Si eligió nombres o puerto distintos, páselos mediante `-Base`, `-Usuario`, `-Servidor` y `-Puerto`. Si PostgreSQL está en otra ruta, use `-BinPostgres`.

```powershell
.\programar_respaldo.ps1 -ClavePublica "$env:LOCALAPPDATA\ProducApp\clave-publica.pem"
.\ejecutar_respaldo.ps1
```

El segundo comando efectúa y comprueba la primera copia. Revise también `$env:LOCALAPPDATA\ProducApp\Respaldo\registro.log` y el resultado de la tarea en el Programador de tareas. Las copias cifradas correctamente completadas se conservan 30 días; las anteriores se eliminan durante una ejecución posterior exitosa. Los PDF reemplazados en borradores se conservan para que una copia simultánea pueda recuperar los documentos referenciados por su instantánea de PostgreSQL.

### Ensayo de restauración

Haga el ensayo en una **base PostgreSQL nueva y vacía**, creada por el administrador y propiedad del usuario de la aplicación, nunca sobre la base en uso. Elija también una carpeta de documentos que no exista. En una terminal con las variables de conexión y `BD_CLAVE` configuradas:

```powershell
$env:PG_BIN = 'C:\Program Files\PostgreSQL\18\bin'
$env:BD_NOMBRE = '<base vacía de prueba>'
.\.venv\Scripts\python.exe respaldo.py restaurar --archivo '..\Respaldo BD Empaque\<archivo.enc>' --privada '<ruta de la clave privada>' --documentos '<ruta nueva de documentos>'
```

El comando solicita la contraseña de la clave privada, verifica el cifrado y rechaza una base o carpeta de destino ocupadas. Verifique la base restaurada, las huellas de documentos y el tiempo empleado antes de considerar probada la recuperación. Durante la restauración se usan archivos temporales sin cifrar del sistema operativo; realícela únicamente en un equipo protegido con disco cifrado. Si falla después de crear la carpeta de documentos, revísela manualmente antes de volver a intentarlo.

## Pruebas

La siguiente opción usa SQLite exclusivamente para ejecutar pruebas automatizadas locales, no como base de datos de despliegue:

```powershell
$env:DESARROLLO = '1'
$env:PRUEBAS_SQLITE = '1'
.\.venv\Scripts\python.exe manage.py test gestion
Remove-Item Env:\PRUEBAS_SQLITE
```

## Pendiente antes de operación

- Validar con la empresa las medidas, el formato de la carta y los resultados de usabilidad, carga y navegadores. La reproducción gráfica se basa en el HTML y no se ha certificado píxel por píxel.
- Crear la base y el usuario reales, programar la copia con la cuenta correspondiente y probar la restauración en su entorno. Configurar almacenamiento externo y supervisión; no se han medido los objetivos de recuperación.
- Configurar HTTPS y el servicio de despliegue, privilegios mínimos de base de datos, protección del almacenamiento y política de tratamiento de datos.
- El prototipo no incluye reemisión directa ni anulación de pedidos. No usarlo como sistema productivo sin completar y validar estos puntos.
