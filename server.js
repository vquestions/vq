import express from "express";
import session from "express-session";
import multer from "multer";
import dotenv from "dotenv";
import fs from "fs";
import fsp from "fs/promises";
import path from "path";
import { fileURLToPath } from "url";

dotenv.config();

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const DATA_DIR = path.join(__dirname, "data");
const UPLOADS_DIR = path.join(__dirname, "uploads");
const PDF_DIR = path.join(UPLOADS_DIR, "pdfs");
const CROPS_DIR = path.join(UPLOADS_DIR, "crops");

const LIVE_FILE = path.join(__dirname, "questions.json");
const DRAFT_FILE = path.join(DATA_DIR, "draft.json");

const ADMIN_PASS = process.env.ADMIN_PASS || "admin123";
const SESSION_SECRET = process.env.SESSION_SECRET || "local-secret";

const app = express();
app.use(express.json({ limit: "25mb" }));
app.use(
  session({
    secret: SESSION_SECRET,
    resave: false,
    saveUninitialized: false,
    cookie: { maxAge: 1000 * 60 * 60 * 4 } // 4 hours
  })
);

async function ensureDirs() {
  for (const dir of [DATA_DIR, UPLOADS_DIR, PDF_DIR, CROPS_DIR]) {
    if (!fs.existsSync(dir)) {
      await fsp.mkdir(dir, { recursive: true });
    }
  }
}

function requireAuth(req, res, next) {
  if (req.session?.authenticated) return next();
  res.status(401).json({ error: "Unauthorized" });
}

function mountLegacyPhysicsYearAliases(app) {
  const mounted = new Set();
  const yearDirName = /^\d{4}$/;

  const shouldMountYear = (year) => {
    if (!yearDirName.test(year)) return false;
    if (mounted.has(year)) return false;
    if (fs.existsSync(path.join(__dirname, year))) return false; // already exists at root
    return true;
  };

  const mountYear = (year, dir) => {
    if (!shouldMountYear(year)) return;
    if (!fs.existsSync(dir)) return;
    app.use(`/${year}`, express.static(dir));
    mounted.add(year);
  };

  const mountYearDirsFrom = (rootDir, { minYear = -Infinity, maxYear = Infinity } = {}) => {
    if (!fs.existsSync(rootDir)) return;
    for (const entry of fs.readdirSync(rootDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      if (!yearDirName.test(entry.name)) continue;
      const year = Number(entry.name);
      if (Number.isNaN(year) || year < minYear || year > maxYear) continue;
      mountYear(entry.name, path.join(rootDir, entry.name));
    }
  };

  // Legacy datasets reference Physics years as `/2015/...` instead of `/Physics/2015/...`
  mountYearDirsFrom(path.join(__dirname, "Physics (First Assessment 2025)"), { minYear: 2025 });
  mountYearDirsFrom(path.join(__dirname, "Physics"), { maxYear: 2024 });
}

function parsedBaseId(rec) {
  if (rec.baseId) return String(rec.baseId);
  if (rec.id) return String(rec.id);
  if (rec.file) return String(rec.file).split(".")[0];
  if (rec.path) return path.parse(rec.path).name;
  return `q_${Math.random().toString(36).slice(2, 8)}`;
}

async function readJson(file) {
  try {
    const raw = await fsp.readFile(file, "utf8");
    return JSON.parse(raw);
  } catch (err) {
    return null;
  }
}

async function writeJson(file, data) {
  const tmp = file + ".tmp";
  await fsp.writeFile(tmp, JSON.stringify(data, null, 2), "utf8");
  await fsp.rename(tmp, file);
}

function validateDataset(data) {
  if (Array.isArray(data)) return null;
  if (!data || typeof data !== "object") return "Dataset must be an object";
  if (!Array.isArray(data.questions)) return "Missing questions array";
  if (!Array.isArray(data.assets)) return "Missing assets array";
  return null;
}

function convertLegacyToDraft(arr) {
  const assets = [];
  const qMap = new Map();
  let counter = 0;
  for (const rec of arr || []) {
    const baseId = parsedBaseId(rec);
    const qKey = [
      rec.subject || "Physics",
      rec.syllabus || "",
      rec.year || "",
      rec.paper || "",
      rec.topic || "",
      rec.season || "",
      rec.zone || "",
      baseId
    ].join("|");
    if (!qMap.has(qKey)) {
      qMap.set(qKey, {
        id: baseId,
        label: rec.baseId || baseId,
        subject: rec.subject || "Physics",
        syllabus: rec.syllabus || "",
        topic: rec.topic || "",
        paper: rec.paper || "",
        year: rec.year || "",
        season: rec.season || "",
        zone: rec.zone || "",
        marks: null,
        assetsQuestion: [],
        assetsAnswer: []
      });
    }
    const assetId = rec.id || `${baseId}_${rec.isAnswer ? "a" : "q"}_${counter++}`;
    assets.push({
      id: assetId,
      type: rec.isAnswer ? "answer" : "question",
      path: rec.path,
      file: rec.file,
      text: rec.text || "",
      sourcePdfId: null,
      page: null,
      bbox: null,
      order: counter
    });
    const q = qMap.get(qKey);
    if (rec.isAnswer) q.assetsAnswer.push(assetId);
    else q.assetsQuestion.push(assetId);
  }
  return { questions: Array.from(qMap.values()), assets, metadata: {} };
}

function normalizeDataset(data) {
  if (!data) return null;
  if (Array.isArray(data)) return convertLegacyToDraft(data);
  if (data.questions && data.assets) return data;
  return null;
}

const storage = multer.diskStorage({
  destination: (req, file, cb) => {
    const dest = file.fieldname === "pdf" ? PDF_DIR : CROPS_DIR;
    cb(null, dest);
  },
  filename: (req, file, cb) => {
    const safeName = file.originalname.replace(/[^a-z0-9._-]/gi, "_");
    const ts = Date.now();
    cb(null, `${ts}_${safeName}`);
  }
});
const upload = multer({ storage });

app.get("/api/status", (req, res) => {
  res.json({ authenticated: !!req.session?.authenticated });
});

app.post("/api/login", (req, res) => {
  const { password } = req.body || {};
  if (password === ADMIN_PASS) {
    req.session.authenticated = true;
    res.json({ ok: true });
  } else {
    res.status(401).json({ error: "Invalid password" });
  }
});

app.post("/api/logout", (req, res) => {
  req.session.destroy(() => {
    res.json({ ok: true });
  });
});

app.get("/api/live", async (req, res) => {
  const data = await readJson(LIVE_FILE);
  if (!data) return res.status(404).json({ error: "questions.json not found" });
  res.json(data);
});

app.get("/api/draft", async (req, res) => {
  let draft = await readJson(DRAFT_FILE);
  if (!draft) {
    const live = await readJson(LIVE_FILE);
    if (!live) return res.status(404).json({ error: "live data missing" });
    draft = normalizeDataset(live) || live;
    await writeJson(DRAFT_FILE, draft);
  } else {
    const normalized = normalizeDataset(draft);
    if (normalized) {
      draft = normalized;
      await writeJson(DRAFT_FILE, draft);
    }
  }
  res.json(draft);
});

app.post("/api/draft/save", requireAuth, async (req, res) => {
  let payload = req.body;
  const error = validateDataset(payload);
  if (error) return res.status(400).json({ error });
  const normalized = normalizeDataset(payload);
  if (normalized) payload = normalized;
  await writeJson(DRAFT_FILE, payload);
  res.json({ ok: true });
});

app.post("/api/draft/publish", requireAuth, async (req, res) => {
  let draft = await readJson(DRAFT_FILE);
  if (!draft) return res.status(400).json({ error: "draft.json missing" });
  const error = validateDataset(draft);
  if (error) return res.status(400).json({ error });
  const normalized = normalizeDataset(draft) || draft;
  await writeJson(LIVE_FILE, normalized);
  res.json({ ok: true, published: true });
});

app.post("/api/upload/pdf", requireAuth, upload.single("pdf"), async (req, res) => {
  if (!req.file) return res.status(400).json({ error: "No file uploaded" });
  const id = path.parse(req.file.filename).name;
  res.json({
    ok: true,
    id,
    filename: req.file.filename,
    url: `/uploads/pdfs/${req.file.filename}`
  });
});

app.post("/api/upload/crop", requireAuth, upload.single("file"), async (req, res) => {
  if (!req.file) return res.status(400).json({ error: "No file uploaded" });
  const id = path.parse(req.file.filename).name;
  const meta = {
    ok: true,
    id,
    filename: req.file.filename,
    url: `/uploads/crops/${req.file.filename}`,
    type: req.body?.type || "question",
    sourcePdfId: req.body?.sourcePdfId || null,
    page: req.body?.page ? Number(req.body.page) : null,
    bbox: req.body?.bbox ? JSON.parse(req.body.bbox) : null
  };
  res.json(meta);
});

app.use("/uploads", express.static(UPLOADS_DIR));
mountLegacyPhysicsYearAliases(app);
app.use(express.static(__dirname));

app.get("/", (req, res) => {
  res.sendFile(path.join(__dirname, "index.html"));
});

app.get("/admin", (req, res) => {
  res.sendFile(path.join(__dirname, "admin.html"));
});

const BASE_PORT = Number(process.env.PORT) || 8000;
const MAX_PORT_TRIES = 10;

async function startServer() {
  await ensureDirs();
  for (let attempt = 0; attempt < MAX_PORT_TRIES; attempt++) {
    const port = BASE_PORT + attempt;
    try {
      await new Promise((resolve, reject) => {
        const server = app.listen(port, () => resolve(server));
        server.once("error", reject);
      });
      const note = attempt ? ` (Port ${BASE_PORT} was busy; using ${port})` : "";
      console.log(`Local Question Bank server running on http://localhost:${port}${note}`);
      return;
    } catch (err) {
      if (err?.code !== "EADDRINUSE") throw err;
    }
  }
  throw new Error(`Unable to find an open port starting at ${BASE_PORT}`);
}

startServer().catch((err) => {
  console.error(err);
  process.exit(1);
});
