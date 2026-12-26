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

// Mail loads the whole mailbox to find a mail by its place, seconds each time, and takes a minute and more to search it.
// By id it is quick. So known mails are asked for by id, and only new ones are looked up by place, newest first.
function readMail(app, job, save = () => {}) {
  if (!app.running()) return { state: "closed" };
  const since = new Date(Date.now() - job.days * 864e5), known = new Set(job.known), again = new Set(job.again);
  const items = [], texts = [], part = { state: "ok", whole: false, items, gone: [], took: { looked: 0 } }, began = Date.now();
  let wanted = true;
  const keep = () => { if (save(part) === false) wanted = false; }; // false when Hearth has stopped waiting
  const add = (m, item) => { items.push(item); if (!known.has(item.id)) texts.push([m, item]); };

  // Goes through the mailboxes of one kind. True if everything recent was reached.
  const look = (kind, top, date, seconds, fresh, seen) => {
    const inner = get(() => top.mailboxes(), []), boxes = inner.length ? inner : [top], end = Date.now() + seconds * 1000;
    const name = (id) => (kind === "sent" ? "sent-" : "") + id;
    let answers = 0, all = true;
    boxes.forEach((box, k) => {
      const where = kind + k, stop = Date.now() + (end - Date.now()) / (boxes.length - k), have = [];
      for (const h of (job.have || []).filter((x) => x.box === where).sort((a, b) => b.ts - a.ts)) {
        try {
          const m = box.messages.byId(Number(h.id.replace("sent-", "")));
          m.id();
          add(m, { id: h.id, known: true, text: null, ...seen(m) });
          have.push(h.id);
        } catch (e) {
          if (e.errorNumber === -1743) throw e;
          if (e.errorNumber === -1728 || e.errorNumber === -1719) part.gone.push(h.id); // it is gone or moved
          else all = false;
        }
      }
      if (have.length) keep();

      const at = (i) => { part.took.looked++; return get(() => { const m = box.messages[i](); return [m, name(m.id()), m[date]()]; }, null); };
      const recent = (x) => x && x[2] > since;
      let x = at(0), n = null, place = (i) => i;
      if (!recent(x)) { // nothing new, or the newest are at the other end
        n = get(() => box.messages.length, null);
        if (n === null) { all = false; return; }
        x = n > 1 ? at(n - 1) : null;
        if (!recent(x)) { answers++; return; }
        place = (j) => n - 1 - j;
      }
      answers++;
      const met = new Set(have);
      for (let i = 0, count = have.length, older = 0, skipped = have.length < 2; ; ) {
        if (!recent(x)) older++;
        else if (!met.has(x[1])) {
          older = 0; count++; met.add(x[1]);
          add(x[0], { id: x[1], box: where, ts: secs(x[2]), text: null, ...seen(x[0]), ...fresh(x[0]) });
          keep();
        } else if (!skipped) { // the known ones are next to each other if the oldest is where it should be
          skipped = true;
          const last = at(place(i + have.length - 1));
          if (last && last[1] === have[have.length - 1]) i += have.length - 1;
        }
        i++;
        if (older > 1 || (count >= job.most && skipped) || (n !== null && i >= n)) break;
        if (!wanted || Date.now() >= stop) { all = false; break; }
        x = at(place(i));
      }
    });
    if (!answers) throw new Error("no answer");
    return all;
  };

  const who = (m) => { const p = person(get(() => m.sender(), "")); return { mid: get(() => m.messageId(), ""), name: p.name, address: p.address, subject: get(() => m.subject(), "") }; };
  let all = look("inbox", app.inbox, "dateReceived", job.seconds,
    (m) => ({ ...who(m), reply_to: person(get(() => m.replyTo(), "")).address }),
    (m) => ({ read: get(() => m.readStatus(), true), flagged: get(() => m.flaggedStatus(), false), replied: get(() => m.wasRepliedTo(), false) }));
  part.took.inbox = (Date.now() - began) / 1000;
  try {
    all = look("sent", app.sentMailbox, "dateSent", job.seconds / 3,
      (m) => ({ ...who(m), to: get(() => m.toRecipients().map((r) => r.address()), []) }), () => ({ read: true, sent: true })) && all;
  } catch (e) { all = false; }
  part.whole = all;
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
  if (!allowed(store, 0, job.ask)) return { state: status(0) ? "denied" : "unasked" };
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
  if (!allowed(store, 1, job.ask)) return { state: status(1) ? "denied" : "unasked" };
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
