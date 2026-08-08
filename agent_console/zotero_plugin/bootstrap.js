const BRIDGE_VERSION = "0.2.0";
const STATUS_PATH = "/clideck-bridge/status";
const ATTACH_PATH = "/clideck-bridge/attach";
const SYNC_PATH = "/clideck-bridge/sync";
const MAX_PAPERS_PER_SYNC = 2000;

function install(_data, _reason) {}

async function startup(_data, _reason) {
  await Zotero.initializationPromise;
  registerEndpoints();
  Zotero.debug(`CliDeck Local Library Bridge ${BRIDGE_VERSION} started`);
}

function shutdown(_data, reason) {
  if (reason === APP_SHUTDOWN) return;
  delete Zotero.Server.Endpoints[STATUS_PATH];
  delete Zotero.Server.Endpoints[ATTACH_PATH];
  delete Zotero.Server.Endpoints[SYNC_PATH];
}

function uninstall(_data, _reason) {}

function registerEndpoints() {
  function StatusEndpoint() {}
  StatusEndpoint.prototype = {
    supportedMethods: ["GET"],
    supportedDataTypes: ["*"],
    permitBookmarklet: false,

    async init(_requestData) {
      try {
        const config = await readConfig();
        return jsonResponse(200, {
          available: true,
          configured: Boolean(config.token && config.allowed_root),
          version: BRIDGE_VERSION,
          capabilities: ["local_collection", "local_items", "linked_pdf"],
          allowed_root: config.allowed_root || "",
          user_library_id: Zotero.Libraries.userLibraryID,
        });
      }
      catch (error) {
        return jsonResponse(200, {
          available: true,
          configured: false,
          version: BRIDGE_VERSION,
          capabilities: [],
          allowed_root: "",
          user_library_id: Zotero.Libraries.userLibraryID,
          reason: safeMessage(error),
        });
      }
    },
  };

  function AttachEndpoint() {}
  AttachEndpoint.prototype = {
    supportedMethods: ["POST"],
    supportedDataTypes: ["application/json"],
    permitBookmarklet: false,

    async init(requestData) {
      try {
        const { config, data } = await authenticatedRequest(requestData);
        const libraryID = userLibraryID(data.library_id);
        const parentKey = text(data.parent_key, 32);
        if (!parentKey) return jsonResponse(400, { error: "parent_key is required." });
        const parent = await Zotero.Items.getByLibraryAndKeyAsync(libraryID, parentKey);
        if (!parent || !parent.isRegularItem()) {
          return jsonResponse(404, { error: "The Zotero parent item was not found." });
        }
        const result = await linkPdf(parent, data, config);
        return jsonResponse(result.already_linked ? 200 : 201, result);
      }
      catch (error) {
        Zotero.logError(error);
        return jsonResponse(errorStatus(error), { error: safeMessage(error) });
      }
    },
  };

  function SyncEndpoint() {}
  SyncEndpoint.prototype = {
    supportedMethods: ["POST"],
    supportedDataTypes: ["application/json"],
    permitBookmarklet: false,

    async init(requestData) {
      try {
        const { config, data } = await authenticatedRequest(requestData);
        const libraryID = userLibraryID(data.library_id);
        const collectionName = text(data.collection_name, 200);
        const papers = Array.isArray(data.papers) ? data.papers : [];
        const dryRun = Boolean(data.dry_run);
        if (!collectionName) return jsonResponse(400, { error: "collection_name is required." });
        if (papers.length > MAX_PAPERS_PER_SYNC) {
          return jsonResponse(400, { error: `A local sync can contain at most ${MAX_PAPERS_PER_SYNC} papers.` });
        }
        const result = await syncLibrary({ libraryID, collectionName, papers, dryRun, config });
        return jsonResponse(200, result);
      }
      catch (error) {
        Zotero.logError(error);
        return jsonResponse(errorStatus(error), { error: safeMessage(error) });
      }
    },
  };

  Zotero.Server.Endpoints[STATUS_PATH] = StatusEndpoint;
  Zotero.Server.Endpoints[ATTACH_PATH] = AttachEndpoint;
  Zotero.Server.Endpoints[SYNC_PATH] = SyncEndpoint;
}

async function syncLibrary({ libraryID, collectionName, papers, dryRun, config }) {
  const index = await buildItemIndex(libraryID);
  let collection = findCollection(libraryID, collectionName);
  const report = {
    dry_run: dryRun,
    collection_name: collectionName,
    collection_key: collection ? collection.key : "",
    collection_uri: collection ? collectionURI(collection) : "",
    will_create_collection: !collection,
    created_collection: false,
    paper_count: papers.length,
    matched_item_count: 0,
    create_item_count: 0,
    add_to_collection_count: 0,
    unchanged_item_count: 0,
    created_item_count: 0,
    added_to_collection_count: 0,
    pdf_to_link_count: 0,
    pdf_already_linked_count: 0,
    linked_count: 0,
    already_linked_count: 0,
    failed_count: 0,
    failures: [],
    complete: false,
  };

  if (!dryRun && !collection) {
    collection = new Zotero.Collection();
    collection.libraryID = libraryID;
    collection.name = collectionName;
    await collection.saveTx();
    report.created_collection = true;
    report.collection_key = collection.key;
    report.collection_uri = collectionURI(collection);
  }

  for (let position = 0; position < papers.length; position += 1) {
    const paper = normalizePaper(papers[position]);
    try {
      let item = matchItem(index, paper);
      const existed = Boolean(item);
      if (existed) report.matched_item_count += 1;
      else report.create_item_count += 1;

      const alreadyInCollection = Boolean(item && collection && item.inCollection(collection.id));
      if (!alreadyInCollection) report.add_to_collection_count += 1;
      else report.unchanged_item_count += 1;

      const pdfPath = await validatePdfPath(paper.pdf_path, config.allowed_root, { requireFile: !dryRun });
      const existingPdf = item ? await findPdfAttachment(item, pdfPath) : null;
      if (pdfPath) {
        if (existingPdf) report.pdf_already_linked_count += 1;
        else report.pdf_to_link_count += 1;
      }
      if (dryRun) continue;

      if (!item) {
        item = await createItem(libraryID, collection.id, paper);
        report.created_item_count += 1;
        report.added_to_collection_count += 1;
        addItemToIndex(index, item);
      }
      else if (!alreadyInCollection) {
        item.addToCollection(collection.id);
        await item.saveTx();
        report.added_to_collection_count += 1;
      }

      if (pdfPath) {
        const currentPdf = existingPdf || await findPdfAttachment(item, pdfPath);
        if (currentPdf) {
          report.already_linked_count += 1;
        }
        else {
          await linkPdf(item, {
            path: pdfPath,
            title: "PDF 原文",
            source_url: paper.pdf_source_url,
          }, config);
          report.linked_count += 1;
        }
      }
    }
    catch (error) {
      report.failures.push({
        index: position,
        article_id: paper.article_id,
        stage: "zotero",
        message: safeMessage(error),
      });
    }
  }
  report.failed_count = report.failures.length;
  report.complete = !dryRun && report.failed_count === 0;
  return report;
}

async function buildItemIndex(libraryID) {
  const index = {
    byKey: new Map(),
    byCliDeckID: new Map(),
    byDOI: new Map(),
    byArxiv: new Map(),
    byTitle: new Map(),
  };
  const items = await Zotero.Items.getAll(libraryID, true, false);
  for (const item of items) {
    if (item && item.isRegularItem()) addItemToIndex(index, item);
  }
  return index;
}

function addItemToIndex(index, item) {
  index.byKey.set(String(item.key || ""), item);
  const extra = String(item.getField("extra") || "");
  const clideckID = extraLine(extra, "CliDeck-ID");
  const doi = normalizeDOI(item.getField("DOI"));
  const arxiv = normalizeArxiv(extraLine(extra, "arXiv") || arxivFromURL(item.getField("url")));
  const title = normalizeTitle(item.getField("title"));
  if (clideckID && !index.byCliDeckID.has(clideckID)) index.byCliDeckID.set(clideckID, item);
  if (doi && !index.byDOI.has(doi)) index.byDOI.set(doi, item);
  if (arxiv && !index.byArxiv.has(arxiv)) index.byArxiv.set(arxiv, item);
  if (title) {
    const matches = index.byTitle.get(title) || [];
    if (!matches.some(existing => existing.id === item.id)) matches.push(item);
    index.byTitle.set(title, matches);
  }
}

function matchItem(index, paper) {
  if (paper.parent_key && index.byKey.has(paper.parent_key)) return index.byKey.get(paper.parent_key);
  if (paper.clideck_id && index.byCliDeckID.has(paper.clideck_id)) return index.byCliDeckID.get(paper.clideck_id);
  if (paper.doi && index.byDOI.has(paper.doi)) return index.byDOI.get(paper.doi);
  if (paper.arxiv_id && index.byArxiv.has(paper.arxiv_id)) return index.byArxiv.get(paper.arxiv_id);
  const titleMatches = index.byTitle.get(paper.normalized_title) || [];
  return titleMatches.length === 1 ? titleMatches[0] : null;
}

function findCollection(libraryID, name) {
  const normalized = normalizeTitle(name);
  const collections = Zotero.Collections.getByLibrary(libraryID, true, false);
  return collections.find(collection => normalizeTitle(collection.name) === normalized) || null;
}

async function createItem(libraryID, collectionID, paper) {
  const item = new Zotero.Item("journalArticle");
  item.libraryID = libraryID;
  item.setField("title", paper.title || "Untitled paper");
  if (paper.year) item.setField("date", paper.year);
  if (paper.venue) item.setField("publicationTitle", paper.venue);
  if (paper.doi) item.setField("DOI", paper.doi);
  if (paper.url) item.setField("url", paper.url);
  if (paper.abstract) item.setField("abstractNote", paper.abstract);
  const extra = [];
  if (paper.arxiv_id) extra.push(`arXiv: ${paper.arxiv_id}`);
  if (paper.clideck_id) extra.push(`CliDeck-ID: ${paper.clideck_id}`);
  if (extra.length) item.setField("extra", extra.join("\n"));
  if (paper.authors.length) item.setCreators(paper.authors.map(authorCreator));
  item.addTag("CliDeck");
  item.addTag("Idea Scout");
  for (const tag of paper.tags) item.addTag(tag);
  item.addToCollection(collectionID);
  await item.saveTx();
  return item;
}

function authorCreator(value) {
  const name = text(value, 500);
  if (name.includes(",")) {
    const [lastName, ...rest] = name.split(",");
    return { firstName: rest.join(",").trim(), lastName: lastName.trim(), creatorType: "author" };
  }
  const parts = name.split(/\s+/).filter(Boolean);
  if (parts.length < 2) return { firstName: "", lastName: name, creatorType: "author", fieldMode: 1 };
  return { firstName: parts.slice(0, -1).join(" "), lastName: parts.at(-1), creatorType: "author" };
}

async function linkPdf(parent, data, config) {
  const filePath = await validatePdfPath(data.path, config.allowed_root, { requireFile: true });
  if (!filePath) throw clientError("path is required.");
  const existing = await findPdfAttachment(parent, filePath);
  if (existing) return attachmentResult(existing, true);
  const attachment = await Zotero.Attachments.linkFromFile({
    file: filePath,
    parentItemID: parent.id,
    title: text(data.title, 250) || "PDF 原文",
    contentType: "application/pdf",
  });
  try {
    const sourceURL = text(data.source_url, 8000);
    if (sourceURL) attachment.setField("url", sourceURL);
    attachment.addTag("Idea Scout PDF");
    await attachment.saveTx();
  }
  catch (error) {
    Zotero.logError(error);
  }
  return attachmentResult(attachment, false);
}

async function findPdfAttachment(parent, filePath = "") {
  for (const attachmentID of parent.getAttachments()) {
    const attachment = Zotero.Items.get(attachmentID);
    if (!attachment || !attachment.isPDFAttachment()) continue;
    if (!filePath) return attachment;
    if (attachment.attachmentLinkMode !== Zotero.Attachments.LINK_MODE_LINKED_FILE) return attachment;
    const existingPath = normalizePath(await attachment.getFilePathAsync());
    if (existingPath && samePath(existingPath, filePath)) return attachment;
  }
  return null;
}

function normalizePaper(value) {
  const paper = value && typeof value === "object" ? value : {};
  const sourceLibraryID = text(paper.source_library_id, 300);
  const articleID = Number(paper.article_id || 0);
  const title = text(paper.title, 1000) || "Untitled paper";
  return {
    article_id: articleID,
    clideck_id: sourceLibraryID && articleID ? `${sourceLibraryID}/${articleID}` : "",
    parent_key: text(paper.parent_key, 32),
    title,
    normalized_title: normalizeTitle(title),
    authors: Array.isArray(paper.authors) ? paper.authors.map(value => text(value, 500)).filter(Boolean).slice(0, 100) : [],
    year: text(paper.year, 32),
    venue: text(paper.venue, 1000),
    doi: normalizeDOI(paper.doi),
    arxiv_id: normalizeArxiv(paper.arxiv_id),
    url: text(paper.url, 8000),
    abstract: text(paper.abstract, 30000),
    tags: Array.isArray(paper.tags) ? paper.tags.map(value => text(value, 200)).filter(Boolean).slice(0, 12) : [],
    pdf_path: normalizePath(text(paper.pdf_path, 32000)),
    pdf_source_url: text(paper.pdf_source_url, 8000),
  };
}

async function authenticatedRequest(requestData) {
  const config = await readConfig();
  const suppliedToken = headerValue(requestData.headers, "x-clideck-token");
  if (!config.token || suppliedToken !== config.token) throw forbiddenError("CliDeck bridge token is invalid.");
  return { config, data: requestData.data || {} };
}

function userLibraryID(value) {
  const libraryID = Number(value || Zotero.Libraries.userLibraryID);
  if (libraryID !== Zotero.Libraries.userLibraryID) {
    throw clientError("Local collections and linked files are supported only in the personal Zotero library.");
  }
  return libraryID;
}

async function validatePdfPath(value, allowedRootValue, { requireFile }) {
  const filePath = normalizePath(String(value || ""));
  if (!filePath) return "";
  const allowedRoot = normalizePath(String(allowedRootValue || ""));
  if (!allowedRoot || !isInside(filePath, allowedRoot)) {
    throw forbiddenError("PDF path is outside the configured CliDeck directory.");
  }
  if (!filePath.toLowerCase().endsWith(".pdf")) throw clientError("The requested file is not a PDF.");
  if (requireFile && !(await IOUtils.exists(filePath))) throw clientError("The requested PDF file does not exist.");
  return filePath;
}

async function readConfig() {
  const localAppData = Services.env.get("LOCALAPPDATA");
  if (!localAppData) throw new Error("LOCALAPPDATA is unavailable.");
  const configPath = PathUtils.join(localAppData, "CliDeck", "zotero-bridge.json");
  const contents = await Zotero.File.getContentsAsync(configPath);
  const config = JSON.parse(contents);
  return config && typeof config === "object" ? config : {};
}

function normalizePath(value) {
  if (!value) return "";
  try {
    return PathUtils.normalize(value).replace(/[\\/]+$/, "");
  }
  catch (_error) {
    return "";
  }
}

function isInside(candidate, root) {
  if (!candidate || !root || samePath(candidate, root)) return false;
  const separator = Services.appinfo.OS === "WINNT" ? "\\" : "/";
  return comparablePath(candidate).startsWith(`${comparablePath(root)}${separator}`);
}

function samePath(left, right) {
  return comparablePath(left) === comparablePath(right);
}

function comparablePath(value) {
  return Services.appinfo.OS === "WINNT" ? value.toLowerCase() : value;
}

function normalizeTitle(value) {
  return String(value || "").normalize("NFKC").toLowerCase().replace(/\s+/g, " ").trim();
}

function normalizeDOI(value) {
  return text(value, 500).toLowerCase().replace(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)/i, "").trim();
}

function normalizeArxiv(value) {
  return text(value, 200).toLowerCase().replace(/^arxiv:\s*/i, "").replace(/v\d+$/i, "").trim();
}

function arxivFromURL(value) {
  const match = text(value, 8000).match(/arxiv\.org\/(?:abs|pdf)\/([^?#]+?)(?:\.pdf)?(?:[?#]|$)/i);
  return match ? match[1] : "";
}

function extraLine(extra, label) {
  const prefix = `${label.toLowerCase()}:`;
  const line = String(extra || "").split(/\r?\n/).find(value => value.trim().toLowerCase().startsWith(prefix));
  return line ? line.slice(line.indexOf(":") + 1).trim() : "";
}

function text(value, limit) {
  return String(value == null ? "" : value).trim().slice(0, limit);
}

function headerValue(headers, name) {
  const expected = name.toLowerCase();
  for (const [key, value] of Object.entries(headers || {})) {
    if (key.toLowerCase() === expected) return String(value || "");
  }
  return "";
}

function collectionURI(collection) {
  return `zotero://select/library/collections/${collection.key}`;
}

function attachmentResult(attachment, alreadyLinked) {
  return {
    linked: true,
    already_linked: alreadyLinked,
    attachment_key: attachment.key,
    attachment_uri: `zotero://open-pdf/library/items/${attachment.key}`,
  };
}

function clientError(message) {
  const error = new Error(message);
  error.httpStatus = 400;
  return error;
}

function forbiddenError(message) {
  const error = new Error(message);
  error.httpStatus = 403;
  return error;
}

function errorStatus(error) {
  return Number(error && error.httpStatus) || 500;
}

function jsonResponse(status, value) {
  return [status, "application/json", JSON.stringify(value)];
}

function safeMessage(error) {
  return String(error && error.message ? error.message : error || "Unknown bridge error").slice(0, 1000);
}
