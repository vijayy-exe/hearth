// Hearth Assistant. Reads Mail, Calendar and Reminders for Hearth and writes them to one private file.
// It only reads. It has no code that could send, change or delete anything, and none that uses the network.
ObjC.import("Foundation");
ObjC.import("EventKit");

// A field that cannot be read is left out, but a no from the person always counts
const get = (f, other) => {
  try { const v = f(); return v === undefined || v === null ? other : v; } catch (e) { if (e.errorNumber === -1743) throw e; return other; }
};
const secs = (d) => (d ? d.getTime() / 1000 : null);

function person(text) {
  const m = /^\s*"?(.*?)"?\s*<([^<>]+)>\s*$/.exec(text || "");
  return m ? { name: m[1], address: m[2] } : { name: "", address: (text || "").trim() };
}

// What Mail is asked in AppleScript, since JavaScript has no words for "messages 1 thru 80". Only numbers are filled in.
function batch(name, box, from, to) {
  const where = (box ? `mailbox ${Number(box)} of ` : "") + (name === "inbox" ? "inbox" : "sent mailbox");
  return `with timeout of 25 seconds\ntell application id "com.apple.mail" to get id of messages ${Number(from)} thru ${Number(to)} of ${where}\nend timeout`;
}

function script(source) {
  const why = $(), got = $.NSAppleScript.alloc.initWithSource(source).executeAndReturnError(why);
  if (got.isNil()) {
    const e = new Error("no answer");
    e.errorNumber = Number(ObjC.unwrap(why.objectForKey("NSAppleScriptErrorNumber")));
    throw e;
  }
  return Array.from({ length: Number(got.numberOfItems) }, (_, i) => ObjC.unwrap(got.descriptorAtIndex(i + 1).stringValue));
}

function readMail(app, job, save = () => {}) {
  if (!app.running()) return { state: "closed" };
  const since = new Date(Date.now() - job.days * 864e5), known = new Set(job.known), again = new Set(job.again);
  const items = [], texts = [], part = { state: "ok", whole: false, items, took: { found: 0 } }, began = Date.now();
  let end = 0, wanted = true, cut = false;
  const more = () => { if (wanted && (Date.now() < end || !items.length)) return true; cut = true; return false; };
  const keep = () => { if (save(part) === false) wanted = false; }; // false when Hearth has stopped waiting

  // Mail loads the whole mailbox to find a message by its place, seconds each time, and to search by date it goes
  // through every mail, a minute and more. By id it takes no time. So this asks once for the ids of the newest ones.
  const newest = (top, name, date) => {
    const inner = get(() => top.mailboxes(), []), boxes = inner.length ? inner : [top], found = [];
    let answers = 0;
    boxes.forEach((box, k) => {
      const ids = (from, to) => get(() => script(batch(name, inner.length ? k + 1 : 0, from, to)), null);
      const dated = (list) => (list || []).map((id) => get(() => { const m = box.messages.byId(Number(id)); return [m, m[date]()]; }, null)).filter(Boolean);
      const old = (list) => !list.length || list[0][1] <= since || list[list.length - 1][1] > list[0][1];
      let list = dated(ids(1, job.most)), n = null;
      if (!list.length) { // fewer mails than asked for, or this way does not work here
        n = get(() => box.messages.length, null);
        if (n === null) { cut = true; return; }
        if (n) list = dated(ids(1, Math.min(n, job.most)));
      }
      answers++;
      if (list.length && old(list)) list = list.concat(dated(ids(-list.length, -1))); // the newest are at the end here
      if (!list.length && n) { // one by one, as many as there is time for
        const at = (i) => get(() => { const m = box.messages[i](); return [m, m[date]()]; }, null);
        const first = at(0), last = at(n - 1), back = first && last && last[1] > first[1];
        for (let i = 0, older = 0; i < n && list.length < job.most && older < 10; i++) {
          if (Date.now() >= end) { cut = true; break; }
          const x = at(back ? n - 1 - i : i);
          if (x && x[1] > since) { list.push(x); older = 0; } else older++;
        }
      }
      found.push(...list);
    });
    if (!answers) throw new Error("no answer");
    const seen = new Set();
    const fresh = found.filter(([m, d]) => { const id = String(m.id()); return d > since && !seen.has(id) && seen.add(id); });
    part.took.found += fresh.length;
    return fresh.sort((a, b) => b[1] - a[1]).slice(0, job.most);
  };
  const add = (m, item) => {
    items.push(item);
    if (!known.has(item.id)) texts.push([m, item]);
    keep();
  };

  end = Date.now() + job.seconds * 1000;
  const inbox = newest(app.inbox, "inbox", "dateReceived");
  part.took.search = (Date.now() - began) / 1000;
  end = Date.now() + job.seconds * 1000; // what was found is always read
  for (const [m, date] of inbox) {
    if (!more()) break;
    const from = person(get(() => m.sender(), ""));
    add(m, {
      id: String(m.id()), mid: get(() => m.messageId(), ""), name: from.name, address: from.address,
      reply_to: person(get(() => m.replyTo(), "")).address, to: [], subject: get(() => m.subject(), ""), ts: secs(date),
      read: get(() => m.readStatus(), true), flagged: get(() => m.flaggedStatus(), false), replied: get(() => m.wasRepliedTo(), false),
      bulk: false, sent: false, text: null,
    });
  }
  const all = !cut;
  cut = false;
  end = Date.now() + job.seconds * 500;
  let sent = [];
  part.took.inbox = (Date.now() - began) / 1000;
  try { sent = newest(app.sentMailbox, "sent mailbox", "dateSent"); } catch (e) { cut = true; }
  end = Date.now() + job.seconds * 500;
  for (const [m, date] of sent) {
    if (!more()) break;
    const from = person(get(() => m.sender(), ""));
    add(m, {
      id: "sent-" + m.id(), mid: get(() => m.messageId(), ""), name: from.name, address: from.address, reply_to: "",
      to: get(() => m.toRecipients().map((r) => r.address()), []), subject: get(() => m.subject(), ""), ts: secs(date),
      read: true, flagged: false, replied: false, bulk: false, sent: true, text: null,
    });
  }
  part.whole = all && !cut;
  part.took.all = (Date.now() - began) / 1000;
  keep();

  // Mail can stop answering for minutes at a text it has not downloaded. So texts come after all the rest, one by one,
  // and what failed before comes last. Hearth stops waiting when nothing new is saved for a while.
  texts.sort((a, b) => again.has(a[1].id) - again.has(b[1].id));
  for (const [m, item] of texts) {
    item.tried = true;
    keep();
    if (!wanted) break;
    if (!item.sent) item.bulk = /^(list-id|list-unsubscribe|precedence:\s*(bulk|list)|auto-submitted:\s*auto)/im.test(get(() => m.allHeaders(), ""));
    const text = get(() => m.content(), null);
    item.text = text === null ? null : text.slice(0, 4000);
  }
  return part;
}

function wait(done, seconds) {
  const end = Date.now() + seconds * 1000;
  while (!done() && Date.now() < end) $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.1));
}

let status = (kind) => Number($.EKEventStore.authorizationStatusForEntityType(kind));

// kind 0 is Calendar and 1 is Reminders. macOS asks only the first time.
function allowed(store, kind, ask) {
  const now = () => status(kind);
  if (now() === 0 && ask) {
    const unused = () => {}; // macOS does not reliably call this in an app, so the answer is looked up instead
    if (kind === 0) store.requestFullAccessToEventsWithCompletion(unused);
    else store.requestFullAccessToRemindersWithCompletion(unused);
    wait(() => now() !== 0, 120);
  }
  return now() === 3;
}

const str = (v) => get(() => ObjC.unwrap(v), "");
let each = (list, f) => { const out = []; for (let i = 0; i < Number(list.count); i++) { const x = f(list.objectAtIndex(i)); if (x) out.push(x); } return out; };

function readCalendar(store, job) {
  if (!allowed(store, 0, job.ask)) return { state: "denied" };
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const at = (days) => $.NSDate.dateWithTimeIntervalSince1970(today.getTime() / 1000 + days * 86400);
  const found = store.eventsMatchingPredicate(store.predicateForEventsWithStartDateEndDateCalendars(at(-1), at(job.ahead), $()));
  return { state: "ok", items: each(found, (e) => {
    if (Number(e.status) === 3) return null; // cancelled
    let declined = false;
    const people = e.hasAttendees ? each(e.attendees, (p) => {
      if (p.isCurrentUser) { declined = Number(p.participantStatus) === 3; return null; }
      return { name: str(p.name), email: str(p.URL.resourceSpecifier) };
    }) : [];
    if (declined) return null;
    return { id: str(e.calendarItemIdentifier) + "/" + Number(e.startDate.timeIntervalSince1970), title: str(e.title),
      start: Number(e.startDate.timeIntervalSince1970), end: Number(e.endDate.timeIntervalSince1970), all_day: Boolean(e.isAllDay),
      where: str(e.location), notes: str(e.notes).slice(0, 1500), calendar: str(e.calendar.title), people };
  }) };
}

function readReminders(store, job) {
  if (!allowed(store, 1, job.ask)) return { state: "denied" };
  let got = null;
  const open = store.predicateForIncompleteRemindersWithDueDateStartingEndingCalendars($(), $(), $());
  // This runs on another thread, where using any macOS object ends the app. So it only keeps the list.
  store.fetchRemindersMatchingPredicateCompletion(open, (list) => { got = [list]; });
  wait(() => got, 20);
  if (!got) return { state: "slow" };
  const items = each($(got[0]), (r) => {
    const parts = r.dueDateComponents;
    const due = get(() => Number($.NSCalendar.currentCalendar.dateFromComponents(parts).timeIntervalSince1970), null);
    return { id: str(r.calendarItemIdentifier), title: str(r.title), due: due || null, list: str(r.calendar.title) };
  });
  return { state: "ok", items: items.slice(0, 300) };
}

function run() {
  const args = ObjC.deepUnwrap($.NSProcessInfo.processInfo.arguments);
  const folder = args[args.indexOf("--hearth") + 1];
  if (!args.includes("--hearth") || !folder) return; // opened by hand, there is nothing to do
  const job = JSON.parse(ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(folder + "/job.json", 4, null)));
  const out = {}, store = $.EKEventStore.alloc.init;
  const save = (name, got) => { // kept if something later fails
    out[name] = got;
    return Boolean($(JSON.stringify(out)).writeToFileAtomicallyEncodingError(folder + "/out.json", true, 4, null));
  };
  const part = (name, read) => {
    if (!job[name]) return;
    let got;
    try { got = read(); } catch (e) { got = { state: e.errorNumber === -1743 ? "denied" : "failed" }; }
    save(name, got);
  };
  part("calendar", () => readCalendar(store, job));
  part("reminders", () => readReminders(store, job));
  part("mail", () => readMail(Application("Mail"), job, (got) => save("mail", got)));
}
