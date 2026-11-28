# MediaDrop — versión lista para desplegar

Aplicación Node.js + Express + FFmpeg. Convierte archivos propios a MP3 o MP4 y permite descargar archivos multimedia desde **dominios HTTPS explícitamente autorizados**.

## Publicar en Render

1. Subí los archivos de esta carpeta a un repositorio nuevo de GitHub (con `Dockerfile` y `render.yaml` en la raíz).
2. En https://dashboard.render.com elegí **New > Blueprint** y conectá el repositorio.
3. Confirmá el servicio `mediadrop-app` (si no hay plan gratuito, elegí uno disponible).
4. Esperá el despliegue, abrí la URL `https://...onrender.com` y comprobá `/health`.
5. (Opcional) Para habilitar descargas por enlace, definí `LINK_ALLOWED_HOSTS` con dominios que controles, separados por comas. Sin esa variable la pestaña "Desde enlace" aparece deshabilitada.

## Variables de entorno

| Variable | Por defecto | Qué hace |
|---|---|---|
| `PORT` | 3000 (10000 en Docker) | Puerto del servidor |
| `MAX_JOBS` | 2 (1 en render.yaml) | Conversiones simultáneas |
| `RATE_MAX` | 15 | Peticiones por IP cada 10 minutos |
| `LINK_ALLOWED_HOSTS` | vacío | Dominios permitidos para descarga por enlace |

## Ejecutar localmente

Requiere Node.js >=20 y FFmpeg: `npm install && npm start` → http://localhost:3000

## Limitaciones y seguridad

- Máximo 150 MB por archivo y 120 segundos por conversión.
- Límite por IP en memoria, cabeceras de seguridad y limpieza automática de temporales.
- No admite páginas de YouTube, TikTok, Instagram, Spotify, DRM ni sesiones autenticadas.
- No habilites dominios externos sin auditoría: las descargas remotas aún necesitan protección contra DNS rebinding.
- En hosting gratuito el servicio se suspende por inactividad (el primer acceso puede tardar ~1 min) y tiene poca CPU/RAM.
- Para alto tráfico: autenticación, rate limiting persistente, colas de tareas y monitoreo.
