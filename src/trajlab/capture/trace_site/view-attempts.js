// The Attempts tab: which attempt this trial is, what it was given before it started (note,
// context, transcript, conversation, starting files), the attempt it repairs, and the attempts
// that repair it. Data: GET /api/attempts/<job>/<trial> (src/trajlab/capture/attempts.py).

import { enc, h, icon, note, plural, put, resultPill, section, state, trialHref } from "./core.js";
import { markdown } from "./md.js";

const pairHref = (jobA, a, jobB, b) => `#/pair/${enc(jobA)}/${enc(a)}/${enc(jobB)}/${enc(b)}`;

function factsList(facts) {
  const rows = Object.entries(facts || {}).filter(([, v]) => v !== null && v !== undefined && v !== "");
  if (!rows.length) return null;
  return h("dl", { class: "facts" }, rows.flatMap(([k, v]) => [h("dt", null, k), h("dd", { class: typeof v === "string" && v.startsWith("/") ? "mono small" : "" }, String(v))]));
}

function trialLink(ref) {
  const pill = resultPill(ref.reward, true, false);
  if (!ref.served) {
    return h("span", null, h("code", { class: "small" }, ref.path), " ", pill, h("p", { class: "note" }, "Not under the folder this site serves. Start trajlab trace at a folder above both runs to open it here."));
  }
  return h("span", { class: "attempt-link" }, h("a", { class: "strong", href: trialHref(ref.job, ref.trial) }, ref.trial), h("span", { class: "muted small" }, ` in ${ref.job} `), pill, ref.exception ? h("span", { class: "pill bad" }, ref.exception) : null);
}

function fedCard(item, info) {
  const source = info.source;
  const links = [];
  if (item.source_event && source && source.served) {
    links.push(h("a", { class: "btn small", href: trialHref(source.job, source.trial, "trace", item.source_event), title: "The event of the earlier attempt whose state this is" }, icon("arrowRight"), "This state in the earlier attempt"));
  }
  if (item.input && !item.missing) {
    const url = `/api/attempt-input/${enc(state.job)}/${enc(state.trialName)}?which=${enc(item.input)}`;
    links.push(h("a", { class: "btn small", href: url, target: "_blank", rel: "noopener" }, icon("external"), "Open the file as given"));
  }
  if (item.missing) links.push(h("span", { class: "pill warn" }, "the input file is gone"));
  const text = item.text
    ? h("details", { class: "fed-text", open: item.text.length < 1500 }, h("summary", null, plural(item.text.split("\n").length, "line")), h("pre", { class: "output" }, item.text))
    : null;
  return h("div", { class: `card fed fed-${item.kind}` }, h("h3", null, item.title), factsList(item.facts), text, item.cut ? note("Cut for length; open the file for all of it.") : null, links.length ? h("div", { class: "toolbar" }, links) : null);
}

export function renderAttempts(body) {
  const info = state.attempts;
  if (!info) {
    put(body, h("div", { class: "page" }, note("No attempt records could be read for this trial.")));
    return;
  }
  const here = { job: state.job, trial: state.trialName };
  const head = h(
    "div",
    { class: "card" },
    h("h3", null, info.role === "repair" ? "A repair attempt" : "A first attempt", h("span", { class: "pill accent" }, info.label)),
    info.arm_text ? h("p", null, "Arm ", h("strong", null, info.arm), ": ", info.arm_text, ".") : null,
    info.flow ? h("p", { class: "muted small" }, `Recorded by: ${info.flow}${info.inputs_dir ? ` · inputs in ${info.inputs_dir}` : ""}`) : null,
    factsList(info.facts),
  );
  const source = info.source
    ? section(
        "The attempt it repairs",
        h(
          "div",
          { class: "card" },
          trialLink(info.source),
          info.source.served
            ? h("div", { class: "toolbar" }, h("a", { class: "btn small", href: pairHref(info.source.job, info.source.trial, here.job, here.trial) }, icon("columns"), "Compare: earlier attempt (A) and this one (B)"))
            : null,
        ),
      )
    : null;
  const fed = info.fed.length
    ? section("What it was given before it started", ...info.fed.map((item) => fedCard(item, info)))
    : section("What it was given before it started", note("Nothing beyond the task: no note, context, conversation, or earlier files are recorded for it."));
  const prompt = state.trace && state.trace.trial.instruction
    ? section("The prompt as the agent received it", h("details", { class: "card" }, h("summary", null, "The first user message of the trajectory: the note or context above, then the task"), markdown(state.trace.trial.instruction)))
    : null;
  const analysis = info.analysis
    ? section("Analyzer's answer about this attempt", h("div", { class: "card" }, factsList({ agent: info.analysis.agent, model: info.analysis.model, error: info.analysis.error }), h("pre", { class: "output" }, info.analysis.text)))
    : null;
  const repairs = info.repairs.length
    ? section(
        `Attempts that started from this one (${info.repairs.length})`,
        h(
          "div",
          { class: "card" },
          h(
            "table",
            { class: "table" },
            h("thead", null, h("tr", null, h("th", null, "Attempt"), h("th", null, "Trial"), h("th", null, "Result"), h("th"))),
            h(
              "tbody",
              null,
              info.repairs.map((r) =>
                h(
                  "tr",
                  null,
                  h("td", null, r.label),
                  h("td", null, r.served ? h("a", { href: trialHref(r.job, r.trial, "attempts") }, r.trial, h("span", { class: "muted small" }, ` · ${r.job}`)) : h("code", { class: "small" }, r.path)),
                  h("td", null, resultPill(r.reward, true, false), r.exception ? h("span", { class: "pill bad" }, r.exception) : null),
                  h("td", null, r.served ? h("a", { class: "btn small", href: pairHref(here.job, here.trial, r.job, r.trial) }, icon("columns"), "Compare") : null),
                ),
              ),
            ),
          ),
        ),
      )
    : null;
  put(body, h("div", { class: "page attempts-page" }, head, source, fed, prompt, analysis, repairs));
}
