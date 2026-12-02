# DragonGlass

Aplicación local, gratuita y de código abierto para reflejar y controlar dispositivos **Android** desde una PC con **Windows** en tiempo real (**1080p @ 60 FPS**), con soporte multipantalla, capturas directas al portapapeles de Windows y grabación sin recodificación.

## Funcionalidades principales

- **Reflejo USB sin abrir app en el teléfono (estilo Vysor/scrcpy):** motor propio en Kotlin (`UsbMirrorServer` vía `app_process`) con codificación hardware `MediaCodec` H.264 a 60 FPS e inyección táctil directa en memoria (`InputManager`, < 5 ms) con arrastre en vivo (`touch_down` / `touch_move` / `touch_up`).
- **Reflejo por Wi-Fi (red local):** app Android en Kotlin (`MediaProjection` + `ForegroundService` + `ScreenglassInputService` para control táctil por red) con descubrimiento automático por UDP.
- **Gestor multipantalla (Obsidian Studio Dark):** detecta dispositivos USB y Wi-Fi en paralelo; cada teléfono se abre en su propia ventana flotante redimensionable con controles de captura, grabación, volumen, ajuste de proporción, siempre encima y barra de navegación (`◁ ○ ▢`).
- **Capturas directas al portapapeles de Windows (`Ctrl+C`):** copia instantánea en formato nativo `CF_DIB`.
- **Grabación sin recodificación (`Ctrl+R`):** remux directo del flujo H.264 mediante `PyAV` hacia `.mp4` fragmentado (compatible con Windows y resistente a desconexiones) o `.mkv`, con consumo mínimo de CPU.
- **Configuración persistente:** guarda tus ajustes en `%APPDATA%\DragonGlass\settings.json` (PC) y `SharedPreferences` (Android).

## Arquitectura del repositorio

```text
├── android/                  # Cliente Android + motor USB app_process (Kotlin)
│   └── app/src/main/java/com/screenglass/app/
│       ├── capture/          # MediaProjection + ForegroundService + VideoEncoder (H.264)
│       ├── control/          # AccessibilityService para control táctil por Wi-Fi
│       ├── model/            # Configuración de stream y modos de conexión
│       ├── protocol/         # Framing binario compartido (v1)
│       ├── shell/            # UsbMirrorServer (app_process + DisplayManager/SurfaceControl + InputManager)
│       └── transport/        # TcpTransport bidireccional, DiscoveryBeacon UDP y Bluetooth
├── pc/                       # Aplicación de escritorio Windows (Python + PySide6 + PyAV)
│   ├── screenglass/
│   │   ├── assets/           # Íconos DragonGlass (.ico / .png)
│   │   ├── media/            # Decodificador H.264 baja latencia y grabador MP4/MKV sin recodificar
│   │   ├── transport/        # MultiClientTcpServer, AdbHelper y AdbAppProcessRunner
│   │   ├── ui/               # Hub multipantalla, ventanas flotantes y tema Obsidian Dark
│   │   ├── clipboard.py      # Capturas al portapapeles de Windows (CF_DIB)
│   │   ├── discovery.py      # Listener UDP de descubrimiento Wi-Fi
│   │   ├── protocol.py       # Parser del protocolo binario v1
│   │   └── settings.py       # Persistencia en %APPDATA%\DragonGlass\settings.json
│   ├── tests/                # Pruebas unitarias
│   └── build_exe.ps1         # Empaquetado portable de DragonGlass.exe (PyInstaller)
├── docs/
│   └── protocol.md           # Especificación del protocolo binario Android <-> PC
└── .github/workflows/
    └── release.yml           # Compilación reproducible en GitHub Actions
```

## Desarrollo y compilación local

### 1. Receptor PC (Windows, Python 3.11+)

```powershell
cd pc
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m screenglass
```

Para generar el ejecutable portable `pc/dist/DragonGlass.exe`:

```powershell
powershell -ExecutionPolicy Bypass -File pc\build_exe.ps1
```

### 2. Cliente Android y motor USB (`android/`)

1. Abrir `android/` en **Android Studio** (Gradle 8.13 / JDK 17+ / Android SDK 36).
2. Compilar `assembleDebug` para generar `DragonGlass.apk` (API 26+, Android 8.0 o superior).

## Política de firma de código (Code Signing Policy)

Los binarios oficiales publicados en GitHub Releases se compilan exclusivamente desde este repositorio público mediante **GitHub Actions** (`.github/workflows/release.yml`) a partir de tags versionados (`v*`), aprobados y mantenidos por el autor del proyecto (`AllanJMZ`). Este proyecto es 100% código abierto bajo licencia [MIT](LICENSE) y no incluye código propietario ni software no deseado.

## Licencia

Distribuido bajo licencia [MIT](LICENSE).
