// Reads the text of one PDF or picture that comes in on standard input. Runs in a sandbox, see reader.py.
// Writes one JSON object: pages, how many were read as pictures, and how many were left out.
ObjC.import('Foundation');
ObjC.import('ImageIO');
ObjC.import('PDFKit');
ObjC.import('Vision');

const SIDE = 4000;  // pixels, so that a small file cannot unfold into a huge picture

function see(handler) {
  const ask = $.VNRecognizeTextRequest.alloc.init;
  ask.recognitionLevel = 0;  // accurate
  ask.usesLanguageCorrection = true;
  if (ask.respondsToSelector('setAutomaticallyDetectsLanguage:')) ask.automaticallyDetectsLanguage = true;
  if (!handler.performRequestsError($([ask]), Ref())) throw new Error('unseen');
  return ask.results.js.map((o) => o.topCandidates(1).js[0].string.js).join('\n');
}

function picture(data) {
  const source = $.CGImageSourceCreateWithData(data, $());
  const how = $({ kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true, kCGImageSourceThumbnailMaxPixelSize: SIDE });
  const image = $.CGImageSourceCreateThumbnailAtIndex(source, 0, how);
  if (!image) throw new Error('unreadable');
  return see($.VNImageRequestHandler.alloc.initWithCGImageOptions(image, $({})));
}

function page(p) {
  const size = p.boundsForBox(1).size, scale = Math.min(2.5, SIDE / Math.max(size.width, size.height, 1));
  const small = p.thumbnailOfSizeForBox($.NSMakeSize(size.width * scale, size.height * scale), 1);
  return see($.VNImageRequestHandler.alloc.initWithDataOptions(small.TIFFRepresentation, $({})));
}

function run(argv) {
  const [kind, most, seconds, chars] = [argv[0], +argv[1], +argv[2], +argv[3]];
  const data = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile, end = Date.now() + seconds * 1000;
  if (kind !== 'pdf') return JSON.stringify({ pages: [picture(data)], seen: 1, left: 0 });
  const doc = $.PDFDocument.alloc.initWithData(data);
  if (doc.isNil()) return JSON.stringify({ error: 'broken' });
  if (doc.isLocked) return JSON.stringify({ error: 'locked' });
  const pages = [];
  let seen = 0, left = 0, size = 0;
  for (let i = 0; i < doc.pageCount; i++) {
    const p = doc.pageAtIndex(i);
    if (i >= most || size > chars) { left += doc.pageCount - i; break; }
    let text = (p.string && p.string.js) || '';
    if (text.trim().length < 20) {  // a scan, or nearly empty
      if (Date.now() > end) left++;
      else { try { text = page(p) || text; seen++; } catch (e) { left++; } }
    }
    size += text.length;
    pages.push(text);
  }
  return JSON.stringify({ pages, seen, left });
}
