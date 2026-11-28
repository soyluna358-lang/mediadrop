import express from 'express';
import multer from 'multer';
import {spawn} from 'node:child_process';
import {createWriteStream} from 'node:fs';
import {mkdir, readdir, rm, stat} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {randomUUID} from 'node:crypto';
import {pipeline} from 'node:stream/promises';
import {Transform} from 'node:stream';
import dns from 'node:dns/promises';
import net from 'node:net';

const MAX_BYTES = 150 * 1024 * 1024;
const MAX_JOBS = Number(process.env.MAX_JOBS) || 2;
const FFMPEG_TIMEOUT_MS = 120000;
const RATE_WINDOW_MS = 10 * 60 * 1000;
const RATE_MAX = Number(process.env.RATE_MAX) || 15;
const PORT = process.env.PORT || 3000;

const root = path.join(tmpdir(), 'mediadrop');
await mkdir(root, {recursive: true});

const allowedHosts = () => (process.env.LINK_ALLOWED_HOSTS || '')
  .split(',').map(x => x.trim().toLowerCase()).filter(Boolean);

const app = express();
app.disable('x-powered-by');
app.set('trust proxy', 1); // Render está detrás de un proxy: necesario para ver la IP real

// ---------- Cabeceras de seguridad ----------
app.use((_req, res, next) => {
  res.set({
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
    'Content-Security-Policy':
      "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; " +
      "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
  });
  next();
});

app.get('/health', (_req, res) => res.json({status: 'ok'}));
app.get('/api/config', (_req, res) => res.json({
  linkEnabled: allowedHosts().length > 0,
  maxMB: MAX_BYTES / 1024 / 1024
}));

app.use(express.json({limit: '8kb'}));
app.use(express.static('public', {maxAge: '1h'}));

// ---------- Límite simple por IP (en memoria) ----------
const hits = new Map();
setInterval(() => {
  const now = Date.now();
  for (const [ip, list] of hits) {
    const recent = list.filter(t => now - t < RATE_WINDOW_MS);
    recent.length ? hits.set(ip, recent) : hits.delete(ip);
  }
}, 60000).unref();

function rateLimit(req, res, next) {
  const now = Date.now();
  const list = (hits.get(req.ip) || []).filter(t => now - t < RATE_WINDOW_MS);
  if (list.length >= RATE_MAX) {
    return res.status(429).json({error: 'Demasiados intentos. Probá de nuevo en unos minutos.'});
  }
  list.push(now);
  hits.set(req.ip, list);
  next();
}

// ---------- Limpieza de archivos temporales huérfanos ----------
async function cleanup() {
  try {
    const now = Date.now();
    for (const name of await readdir(root)) {
      const file = path.join(root, name);
      const info = await stat(file).catch(() => null);
      if (info && now - info.mtimeMs > 60 * 60 * 1000) await rm(file, {force: true});
    }
  } catch {}
}
cleanup();
setInterval(cleanup, 15 * 60 * 1000).unref();

// ---------- Validación de URL ----------
function privateIP(ip) {
  if (net.isIP(ip) === 4) {
    const p = ip.split('.').map(Number);
    return p[0] === 0 || p[0] === 10 || p[0] === 127 || p[0] >= 224 ||
      (p[0] === 169 && p[1] === 254) ||
      (p[0] === 172 && p[1] >= 16 && p[1] <= 31) ||
      (p[0] === 192 && p[1] === 168) ||
      (p[0] === 100 && p[1] >= 64 && p[1] <= 127) ||
      (p[0] === 198 && [18, 19].includes(p[1]));
  }
  if (net.isIP(ip) === 6) {
    const x = ip.toLowerCase();
    return x === '::1' || x === '::' || x.startsWith('fc') || x.startsWith('fd') ||
      x.startsWith('fe8') || x.startsWith('fe9') || x.startsWith('fea') || x.startsWith('feb') ||
      x.startsWith('::ffff:');
  }
  return true;
}

async function validateURL(raw) {
  let u;
  try { u = new URL(String(raw || '')); } catch { throw Error('El enlace no es válido.'); }
  const allowed = allowedHosts();
  if (!allowed.length) throw Error('Las descargas por enlace están deshabilitadas en este servidor.');
  if (!allowed.includes(u.hostname.toLowerCase())) throw Error('Este dominio no está habilitado para descargas por enlace.');
  if (u.protocol !== 'https:' || u.username || u.password || (u.port && u.port !== '443')) {
    throw Error('Solo se admiten enlaces HTTPS públicos.');
  }
  const records = await dns.lookup(u.hostname, {all: true});
  if (!records.length || records.some(r => privateIP(r.address))) throw Error('Destino no permitido.');
  return u;
}

// ---------- FFmpeg ----------
async function convert(input, format, output) {
  const args = ['-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-threads', '2', '-i', input];
  if (format === 'mp3') {
    args.push('-vn', '-codec:a', 'libmp3lame', '-b:a', '192k');
  } else {
    args.push(
      '-map', '0:v:0', '-map', '0:a?',
      // dimensiones pares + pixel format compatible con todos los reproductores
      '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2', '-pix_fmt', 'yuv420p',
      '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '24',
      '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart'
    );
  }
  args.push(output);

  await new Promise((resolve, reject) => {
    const p = spawn('ffmpeg', args, {stdio: ['ignore', 'ignore', 'pipe']});
    let err = '';
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; p.kill('SIGKILL'); }, FFMPEG_TIMEOUT_MS);
    p.stderr.on('data', d => { err = (err + d).slice(-1000); });
    p.on('error', e => { clearTimeout(timer); reject(e); });
    p.on('close', code => {
      clearTimeout(timer);
      if (code === 0) return resolve();
      if (timedOut) return reject(Error('La conversión tardó demasiado. Probá con un archivo más corto.'));
      if (/Stream map '0:v:0' matches no streams|matches no streams/i.test(err)) {
        return reject(Error('Este archivo no tiene video. Elegí MP3 para extraer solo el audio.'));
      }
      reject(Error('No se pudo convertir el archivo. Verificá que sea un video o audio válido.'));
    });
  });
}

// ---------- Control de concurrencia ----------
let active = 0;
function limitJobs(_req, res, next) {
  if (active >= MAX_JOBS) return res.status(429).json({error: 'Servidor ocupado, probá en unos minutos.'});
  active++;
  let released = false;
  const release = () => { if (!released) { released = true; active--; } };
  // 'close' se dispara siempre (también si el cliente cancela); 'finish' no.
  res.on('close', release);
  next();
}

app.post('/api/convert', rateLimit, limitJobs, upload(), async (req, res) => {
  const input = req.file?.path;
  let output;
  try {
    if (!input) throw Error('Seleccioná un archivo.');
    const format = req.body.format;
    if (!['mp3', 'mp4'].includes(format)) throw Error('Formato inválido.');
    output = path.join(root, randomUUID() + '.' + format);
    await convert(input, format, output);
    res.download(output, 'mediadrop.' + format, async () => {
      await Promise.allSettled([rm(input, {force: true}), rm(output, {force: true})]);
    });
  } catch (e) {
    if (input) await rm(input, {force: true});
    if (output) await rm(output, {force: true});
    res.status(400).json({error: e.message});
  }
});

function upload() {
  const m = multer({dest: root, limits: {fileSize: MAX_BYTES, files: 1}});
  return m.single('file');
}

app.post('/api/link', rateLimit, limitJobs, async (req, res) => {
  let output;
  try {
    const u = await validateURL(req.body?.url);
    const response = await fetch(u, {redirect: 'manual', signal: AbortSignal.timeout(60000)});
    if (response.status >= 300 && response.status < 400) throw Error('No se admiten redirecciones.');
    if (!response.ok) throw Error('No se pudo acceder al archivo.');

    const type = response.headers.get('content-type') || '';
    if (!/^(video|audio)\/(mp4|mpeg|webm|ogg|wav|x-wav|quicktime|aac|mp3)/i.test(type)) {
      throw Error('El enlace no apunta a un archivo multimedia compatible.');
    }
    const size = Number(response.headers.get('content-length') || 0);
    if (size > MAX_BYTES) throw Error('Archivo demasiado grande.');

    const extension = type.includes('mp4') ? 'mp4' : type.includes('mpeg') ? 'mp3' :
      type.includes('webm') ? 'webm' : type.includes('ogg') ? 'ogg' :
      type.includes('wav') ? 'wav' : type.includes('quicktime') ? 'mov' : 'aac';
    output = path.join(root, randomUUID() + '.' + extension);

    let received = 0;
    const limit = new Transform({
      transform(chunk, _enc, cb) {
        received += chunk.length;
        cb(received > MAX_BYTES ? Error('Archivo demasiado grande.') : null, chunk);
      }
    });
    await pipeline(response.body, limit, createWriteStream(output));
    res.download(output, 'mediadrop.' + extension, async () => { await rm(output, {force: true}); });
  } catch (e) {
    if (output) await rm(output, {force: true});
    res.status(400).json({error: e.message});
  }
});

app.use((_req, res) => res.status(404).json({error: 'No encontrado.'}));
app.use((err, _req, res, _next) => {
  res.status(400).json({error: err.code === 'LIMIT_FILE_SIZE' ? 'El archivo supera 150 MB.' : err.message});
});

const server = app.listen(PORT, () => console.log('MediaDrop en http://localhost:' + PORT));
server.requestTimeout = 10 * 60 * 1000;
process.on('SIGTERM', () => server.close(() => process.exit(0)));
