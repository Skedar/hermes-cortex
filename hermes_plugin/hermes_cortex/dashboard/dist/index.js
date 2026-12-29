(function () {
  "use strict";
  const SDK = window.__HERMES_PLUGIN_SDK__;
  if (!SDK || !window.__HERMES_PLUGINS__) return;

  const React = SDK.React;
  const h = React.createElement;
  const API_BASE = "/api/plugins/hermes-cortex";

  function api(path, options) {
    return SDK.fetchJSON(API_BASE + path, options);
  }

  function CortexPage() {
    const [stats, setStats] = React.useState(null);
    const [items, setItems] = React.useState([]);
    const [query, setQuery] = React.useState("");
    const [projectFilter, setProjectFilter] = React.useState("");
    const [kindFilter, setKindFilter] = React.useState("");
    const [sourceFilter, setSourceFilter] = React.useState("");
    const [loading, setLoading] = React.useState(true);
    const [error, setError] = React.useState("");
    const [notice, setNotice] = React.useState("");
    const [showNew, setShowNew] = React.useState(false);
    const [newMode, setNewMode] = React.useState("memory");
    const [showConnect, setShowConnect] = React.useState(false);

    const [formTitle, setFormTitle] = React.useState("");
    const [formProject, setFormProject] = React.useState("global");
    const [formKind, setFormKind] = React.useState("decision");
    const [formTags, setFormTags] = React.useState("");
    const [formContent, setFormContent] = React.useState("");
    const [formNextSteps, setFormNextSteps] = React.useState("");
    const [saving, setSaving] = React.useState(false);

    const loadAll = React.useCallback(function (q, proj, kind, src) {
      setLoading(true);
      setError("");
      const statsReq = api("/stats");
      let listReq;
      if (q && q.trim()) {
        listReq = api("/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            query: q.trim(),
            project: proj || null,
            kind: kind || null,
            source_prefix: src || null,
            limit: 30,
          }),
        }).then(function (d) {
          return (d.hits || []).map(function (hit) {
            return Object.assign({}, hit.memory, {
              _score: hit.score,
              _sim: hit.semantic_similarity,
            });
          });
        });
      } else {
        const qs = new URLSearchParams({ limit: "40" });
        if (proj) qs.set("project", proj);
        if (kind) qs.set("kind", kind);
        if (src) qs.set("source_prefix", src);
        listReq = api("/memories?" + qs.toString()).then(function (d) {
          return d.items || [];
        });
      }

      Promise.all([statsReq, listReq])
        .then(function (res) {
          setStats(res[0]);
          setItems(res[1]);
        })
        .catch(function (err) {
          setError(String(err && err.message ? err.message : err));
        })
        .finally(function () {
          setLoading(false);
        });
    }, []);

    React.useEffect(function () {
      loadAll("", "", "", "");
    }, [loadAll]);

    function handleSearchSubmit(e) {
      e.preventDefault();
      loadAll(query, projectFilter, kindFilter, sourceFilter);
    }

    function handleReset() {
      setQuery("");
      setProjectFilter("");
      setKindFilter("");
      setSourceFilter("");
      loadAll("", "", "", "");
    }

    function handleReindex() {
      setNotice("Reindexing vault...");
      api("/reindex", { method: "POST" })
        .then(function (res) {
          setNotice("Reindexed " + res.indexed + " memories (" + res.embedded + " embedded).");
          loadAll(query, projectFilter, kindFilter, sourceFilter);
        })
        .catch(function (err) {
          setError(String(err && err.message ? err.message : err));
        });
    }

    function handleSaveSubmit(e) {
      e.preventDefault();
      setSaving(true);
      setError("");
      const tags = formTags.split(",").map(function (t) { return t.trim(); }).filter(Boolean);
      let req;
      if (newMode === "handoff") {
        const steps = formNextSteps.split("\n").map(function (s) { return s.trim(); }).filter(Boolean);
        req = api("/handoffs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            project: formProject.trim() || "global",
            from_agent: "webapp:user",
            to_agent: "any",
            summary: formContent.trim(),
            next_steps: steps,
            tags: tags,
          }),
        });
      } else {
        req = api("/memories", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: formTitle.trim(),
            content: formContent.trim(),
            kind: formKind,
            project: formProject.trim() || "global",
            source: "webapp:user",
            tags: tags,
            importance: 3,
          }),
        });
      }

      req
        .then(function () {
          setFormTitle("");
          setFormContent("");
          setFormTags("");
          setFormNextSteps("");
          setShowNew(false);
          setNotice(newMode === "handoff" ? "Handoff saved." : "Memory saved.");
          loadAll(query, projectFilter, kindFilter, sourceFilter);
        })
        .catch(function (err) {
          setError(String(err && err.message ? err.message : err));
        })
        .finally(function () {
          setSaving(false);
        });
    }

    const origin = window.location.origin;
    const connectCmd = "hermes-cortex connect --hub-url " + origin + " --token <HERMES_DASHBOARD_SESSION_TOKEN>";
    const projects = (stats && stats.projects) || [];
    const sources = (stats && stats.by_source) || [];

    return h("div", { className: "hc-page" },
      h("header", { className: "hc-header" },
        h("div", { className: "hc-title-wrap" },
          h("h1", { className: "hc-title" }, "Hermes Cortex"),
          h("p", { className: "hc-subtitle" }, "Shared bidirectional memory between Hermes Agent and external AI tools.")
        ),
        h("div", { className: "hc-actions" },
          h("button", {
            type: "button",
            className: "hc-btn hc-btn-primary",
            onClick: function () { setShowNew(!showNew); }
          }, showNew ? "Close" : "+ New Memory / Handoff"),
          h("button", {
            type: "button",
            className: "hc-btn",
            onClick: function () { setShowConnect(!showConnect); }
          }, "Connect External Tool"),
          h("button", {
            type: "button",
            className: "hc-btn",
            onClick: handleReindex
          }, "Reindex Vault")
        )
      ),

      stats && h("section", { className: "hc-stats" },
        h("div", { className: "hc-stat" },
          h("span", { className: "hc-stat-val" }, String(stats.active)),
          h("span", { className: "hc-stat-lbl" }, "Active Memories")
        ),
        h("div", { className: "hc-stat" },
          h("span", { className: "hc-stat-val" }, String(stats.embedded)),
          h("span", { className: "hc-stat-lbl" }, stats.embeddings_enabled ? "Embedded (TEI)" : "FTS5 Lexical")
        ),
        h("div", { className: "hc-stat" },
          h("span", { className: "hc-stat-val" }, String(projects.length)),
          h("span", { className: "hc-stat-lbl" }, "Projects")
        ),
        h("div", { className: "hc-stat" },
          h("span", { className: "hc-stat-val" }, String(sources.length)),
          h("span", { className: "hc-stat-lbl" }, "Connected Sources")
        )
      ),

      showConnect && h("section", { className: "hc-panel hc-connect" },
        h("div", { className: "hc-panel-head" }, "Connect external AI tools (Antigravity, Claude Code, Codex, OpenCode, Cursor, Pi)"),
        h("p", { className: "hc-muted" }, "Run this on your PC or notebook to share this Hermes memory over local loopback or LAN:"),
        h("pre", { className: "hc-code" }, "uv tool install git+https://github.com/Skedar/hermes-cortex.git\n" + connectCmd),
        h("p", { className: "hc-muted" }, "Uses Hermes's built-in session-token auth (HERMES_DASHBOARD_SESSION_TOKEN in your Hermes .env). Vault path: " + (stats ? stats.vault_dir : ""))
      ),

      showNew && h("form", { className: "hc-panel hc-form", onSubmit: handleSaveSubmit },
        h("div", { className: "hc-tabs" },
          h("button", { type: "button", className: "hc-tab" + (newMode === "memory" ? " active" : ""), onClick: function () { setNewMode("memory"); } }, "Memory"),
          h("button", { type: "button", className: "hc-tab" + (newMode === "handoff" ? " active" : ""), onClick: function () { setNewMode("handoff"); } }, "Handoff")
        ),
        h("div", { className: "hc-form-grid" },
          newMode === "memory" && h("input", {
            className: "hc-input",
            placeholder: "Title",
            value: formTitle,
            required: true,
            onChange: function (e) { setFormTitle(e.target.value); }
          }),
          h("input", {
            className: "hc-input",
            placeholder: "Project (e.g. global, myapp)",
            value: formProject,
            onChange: function (e) { setFormProject(e.target.value); }
          }),
          newMode === "memory" && h("select", {
            className: "hc-input",
            value: formKind,
            onChange: function (e) { setFormKind(e.target.value); }
          },
            ["fact", "decision", "preference", "procedure", "episode", "handoff"].map(function (k) {
              return h("option", { key: k, value: k }, k);
            })
          ),
          h("input", {
            className: "hc-input",
            placeholder: "Tags (comma-separated)",
            value: formTags,
            onChange: function (e) { setFormTags(e.target.value); }
          })
        ),
        h("textarea", {
          className: "hc-textarea",
          rows: 4,
          required: true,
          placeholder: newMode === "handoff" ? "Handoff summary for Hermes or external AI tools..." : "Memory content (secrets are redacted automatically)...",
          value: formContent,
          onChange: function (e) { setFormContent(e.target.value); }
        }),
        newMode === "handoff" && h("textarea", {
          className: "hc-textarea",
          rows: 2,
          placeholder: "Next steps (one per line, optional)",
          value: formNextSteps,
          onChange: function (e) { setFormNextSteps(e.target.value); }
        }),
        h("div", { className: "hc-form-foot" },
          h("button", { type: "submit", className: "hc-btn hc-btn-primary", disabled: saving }, saving ? "Saving..." : "Save to Cortex")
        )
      ),

      h("form", { className: "hc-toolbar", onSubmit: handleSearchSubmit },
        h("input", {
          className: "hc-input hc-search",
          placeholder: "Search shared memories (FTS5 + semantic if TEI enabled)...",
          value: query,
          onChange: function (e) { setQuery(e.target.value); }
        }),
        h("select", {
          className: "hc-input hc-select",
          value: projectFilter,
          onChange: function (e) {
            setProjectFilter(e.target.value);
            loadAll(query, e.target.value, kindFilter, sourceFilter);
          }
        },
          h("option", { value: "" }, "All projects"),
          projects.map(function (p) { return h("option", { key: p.project, value: p.project }, p.project + " (" + p.count + ")"); })
        ),
        h("select", {
          className: "hc-input hc-select",
          value: kindFilter,
          onChange: function (e) {
            setKindFilter(e.target.value);
            loadAll(query, projectFilter, e.target.value, sourceFilter);
          }
        },
          h("option", { value: "" }, "All kinds"),
          ["fact", "decision", "preference", "handoff", "procedure", "episode"].map(function (k) {
            return h("option", { key: k, value: k }, k);
          })
        ),
        h("select", {
          className: "hc-input hc-select",
          value: sourceFilter,
          onChange: function (e) {
            setSourceFilter(e.target.value);
            loadAll(query, projectFilter, kindFilter, e.target.value);
          }
        },
          h("option", { value: "" }, "All sources"),
          sources.map(function (s) { return h("option", { key: s.source, value: s.source }, s.source + " (" + s.count + ")"); })
        ),
        h("button", { type: "submit", className: "hc-btn hc-btn-primary" }, "Search"),
        h("button", { type: "button", className: "hc-btn", onClick: handleReset }, "Reset")
      ),

      notice && h("div", { className: "hc-notice" }, notice),
      error && h("div", { className: "hc-error" }, error),

      loading
        ? h("div", { className: "hc-empty" }, "Loading Cortex memories...")
        : items.length === 0
          ? h("div", { className: "hc-empty" }, "No memories matched your filter yet.")
          : h("section", { className: "hc-list" },
              items.map(function (m) {
                return h("article", { key: m.id, className: "hc-card" },
                  h("div", { className: "hc-card-top" },
                    h("div", { className: "hc-badges" },
                      h("span", { className: "hc-badge hc-badge-kind" }, m.kind),
                      h("span", { className: "hc-badge hc-badge-source" }, m.source),
                      h("span", { className: "hc-badge hc-badge-proj" }, m.project),
                      typeof m._sim === "number" && h("span", { className: "hc-badge hc-badge-sim" }, "sim " + m._sim.toFixed(2))
                    ),
                    h("span", { className: "hc-date" }, (m.updated_at || "").replace("T", " ").replace("Z", " UTC"))
                  ),
                  h("h3", { className: "hc-card-title" }, m.title),
                  h("pre", { className: "hc-card-body" }, m.content),
                  h("div", { className: "hc-card-foot" },
                    h("div", { className: "hc-tags" },
                      (m.tags || []).map(function (t) {
                        return h("span", { key: t, className: "hc-tag" }, "#" + t);
                      })
                    ),
                    h("span", { className: "hc-id" }, m.id)
                  )
                );
              })
            )
    );
  }

  window.__HERMES_PLUGINS__.register("hermes-cortex", CortexPage);
})();
