/**
 * Hermes Cortex — Unified Desktop & Webapp UI half (`plugins/hermes-cortex/desktop/plugin.js`).
 *
 * Loaded natively by Hermes Webapp (:9120) and Hermes Desktop via `@hermes/plugin-sdk`.
 * Talks to `plugins/hermes-cortex/dashboard/plugin_api.py` through `ctx.rest` (scoped to
 * `/api/plugins/hermes-cortex`).
 */

import {
  Badge,
  Button,
  Codicon,
  CopyButton,
  EmptyState,
  ErrorState,
  host,
  Input,
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  Textarea,
  useQuery,
  useQueryClient
} from '@hermes/plugin-sdk'
import { useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'hermes-cortex'

function formatDate(iso) {
  if (!iso) return ''
  return String(iso).replace('T', ' ').replace('Z', ' UTC')
}

function StatCard({ label, value }) {
  return jsxs('div', {
    className: 'rounded-lg border px-3.5 py-2.5 flex flex-col gap-0.5',
    style: {
      borderColor: 'rgba(168, 85, 247, 0.28)',
      background: 'rgba(124, 58, 237, 0.08)'
    },
    children: [
      jsx('span', {
        className: 'text-xl font-semibold tabular-nums',
        style: { color: '#c084fc' },
        children: String(value ?? 0)
      }),
      jsx('span', {
        className: 'text-xs text-(--ui-text-tertiary)',
        children: label
      })
    ]
  })
}

function CortexPage({ rest }) {
  const queryClient = useQueryClient()
  const [searchInput, setSearchInput] = useState('')
  const [activeQuery, setActiveQuery] = useState('')
  const [projectFilter, setProjectFilter] = useState('')
  const [kindFilter, setKindFilter] = useState('')
  const [sourceFilter, setSourceFilter] = useState('')
  const [showNew, setShowNew] = useState(false)
  const [newMode, setNewMode] = useState('memory')
  const [showConnect, setShowConnect] = useState(false)

  const [formTitle, setFormTitle] = useState('')
  const [formProject, setFormProject] = useState('global')
  const [formKind, setFormKind] = useState('decision')
  const [formTags, setFormTags] = useState('')
  const [formContent, setFormContent] = useState('')
  const [formNextSteps, setFormNextSteps] = useState('')
  const [saving, setSaving] = useState(false)
  const [reindexing, setReindexing] = useState(false)

  const statsQuery = useQuery({
    queryKey: ['hermes-cortex', 'stats'],
    queryFn: () => rest('/stats'),
    refetchInterval: 30_000
  })

  const listQuery = useQuery({
    queryKey: ['hermes-cortex', 'list', activeQuery, projectFilter, kindFilter, sourceFilter],
    queryFn: async () => {
      if (activeQuery.trim()) {
        const res = await rest('/search', {
          method: 'POST',
          body: {
            query: activeQuery.trim(),
            project: projectFilter || null,
            kind: kindFilter || null,
            source_prefix: sourceFilter || null,
            limit: 30
          }
        })
        return (res?.hits || []).map(h => ({
          ...h.memory,
          _score: h.score,
          _sim: h.semantic_similarity
        }))
      }
      const qs = new URLSearchParams({ limit: '50' })
      if (projectFilter) qs.set('project', projectFilter)
      if (kindFilter) qs.set('kind', kindFilter)
      if (sourceFilter) qs.set('source_prefix', sourceFilter)
      const res = await rest(`/memories?${qs.toString()}`)
      return res?.items || []
    }
  })

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ['hermes-cortex'] })
  }

  const handleSearch = e => {
    e.preventDefault()
    setActiveQuery(searchInput.trim())
  }

  const handleReset = () => {
    setSearchInput('')
    setActiveQuery('')
    setProjectFilter('')
    setKindFilter('')
    setSourceFilter('')
  }

  const handleReindex = async () => {
    setReindexing(true)
    try {
      const res = await rest('/reindex', { method: 'POST' })
      host.notify({
        kind: 'success',
        message: `Cortex reindexed ${res?.indexed ?? 0} memories (${res?.embedded ?? 0} embedded).`
      })
      refreshAll()
    } catch (err) {
      host.notify({ kind: 'error', message: `Reindex failed: ${err?.message || err}` })
    } finally {
      setReindexing(false)
    }
  }

  const handleSave = async e => {
    e.preventDefault()
    if (!formContent.trim()) return
    setSaving(true)
    const tags = formTags
      .split(',')
      .map(t => t.trim())
      .filter(Boolean)

    try {
      if (newMode === 'handoff') {
        const nextSteps = formNextSteps
          .split('\n')
          .map(s => s.trim())
          .filter(Boolean)
        await rest('/handoffs', {
          method: 'POST',
          body: {
            project: formProject.trim() || 'global',
            from_agent: 'webapp:user',
            to_agent: 'any',
            summary: formContent.trim(),
            next_steps: nextSteps,
            tags
          }
        })
        host.notify({ kind: 'success', message: 'Handoff saved to Cortex.' })
      } else {
        await rest('/memories', {
          method: 'POST',
          body: {
            title: formTitle.trim() || 'Untitled memory',
            content: formContent.trim(),
            kind: formKind,
            project: formProject.trim() || 'global',
            source: 'webapp:user',
            tags,
            importance: 3
          }
        })
        host.notify({ kind: 'success', message: 'Memory saved to Cortex.' })
      }
      setFormTitle('')
      setFormContent('')
      setFormTags('')
      setFormNextSteps('')
      setShowNew(false)
      refreshAll()
    } catch (err) {
      host.notify({ kind: 'error', message: `Save failed: ${err?.message || err}` })
    } finally {
      setSaving(false)
    }
  }

  const stats = statsQuery.data
  const items = listQuery.data || []
  const projects = stats?.projects || []
  const sources = stats?.by_source || []
  const origin = typeof window !== 'undefined' && window.location?.origin?.startsWith('http')
    ? window.location.origin
    : 'http://127.0.0.1:9120'
  const connectSnippet = `uv tool install git+https://github.com/Skedar/hermes-cortex.git\nhermes-cortex connect --hub-url ${origin} --token <HERMES_DASHBOARD_SESSION_TOKEN>`

  return jsx('div', {
    className: 'h-full overflow-y-auto',
    children: jsxs('div', {
      className: 'mx-auto flex max-w-5xl flex-col gap-4 px-6 py-6',
      children: [
        // Header
        jsxs('div', {
          className: 'flex flex-wrap items-center justify-between gap-3 border-b pb-4',
          style: { borderColor: 'rgba(168, 85, 247, 0.25)' },
          children: [
            jsxs('div', {
              className: 'flex flex-col gap-1',
              children: [
                jsxs('div', {
                  className: 'flex items-center gap-2',
                  children: [
                    jsx(Codicon, { name: 'database', size: '1.15rem', style: { color: '#c084fc' } }),
                    jsx('h1', {
                      className: 'text-xl font-bold tracking-tight',
                      style: { color: '#d8b4fe' },
                      children: 'Hermes Cortex'
                    }),
                    jsx(Badge, { variant: 'secondary', children: 'v0.2.0' })
                  ]
                }),
                jsx('p', {
                  className: 'text-xs text-(--ui-text-tertiary)',
                  children: 'One shared memory for Hermes Agent & external AI tools (Antigravity, Claude Code, Codex, OpenCode, Cursor, Pi).'
                })
              ]
            }),
            jsxs('div', {
              className: 'flex flex-wrap items-center gap-2',
              children: [
                jsx(Button, {
                  size: 'sm',
                  onClick: () => setShowNew(v => !v),
                  style: { background: '#7c3aed', color: '#ffffff' },
                  children: showNew ? 'Close Form' : '+ New Memory / Handoff'
                }),
                jsx(Button, {
                  size: 'sm',
                  variant: 'outline',
                  onClick: () => setShowConnect(v => !v),
                  children: 'Connect External Tool'
                }),
                jsx(Button, {
                  size: 'sm',
                  variant: 'outline',
                  disabled: reindexing,
                  onClick: handleReindex,
                  children: reindexing ? 'Reindexing…' : 'Reindex Vault'
                }),
                jsx(Button, {
                  size: 'sm',
                  variant: 'ghost',
                  onClick: refreshAll,
                  children: jsx(Codicon, { name: 'refresh', size: '0.85rem' })
                })
              ]
            })
          ]
        }),

        // Stats row
        stats
          ? jsxs('div', {
              className: 'grid grid-cols-2 gap-3 sm:grid-cols-4',
              children: [
                jsx(StatCard, { label: 'Active Memories', value: stats.active }),
                jsx(StatCard, {
                  label: stats.embeddings_enabled ? 'Embedded (TEI)' : 'FTS5 Lexical',
                  value: stats.embedded
                }),
                jsx(StatCard, { label: 'Projects', value: projects.length }),
                jsx(StatCard, { label: 'Connected Sources', value: sources.length })
              ]
            })
          : null,

        // Connect External Tool panel
        showConnect
          ? jsxs('div', {
              className: 'rounded-lg border p-4 flex flex-col gap-2',
              style: {
                borderColor: 'rgba(168, 85, 247, 0.35)',
                background: 'rgba(124, 58, 237, 0.06)'
              },
              children: [
                jsxs('div', {
                  className: 'flex items-center justify-between gap-2',
                  children: [
                    jsx('span', {
                      className: 'text-sm font-semibold',
                      style: { color: '#d8b4fe' },
                      children: 'Connect external AI tools on this PC or over LAN / Tailscale'
                    }),
                    jsx(CopyButton, { text: connectSnippet })
                  ]
                }),
                jsx('pre', {
                  className: 'overflow-x-auto rounded-md border border-border/60 bg-background/80 p-3 font-mono text-xs',
                  children: connectSnippet
                }),
                jsx('p', {
                  className: 'text-xs text-(--ui-text-tertiary)',
                  children: `Vault path: ${stats?.vault_dir || '$HERMES_HOME/cortex/vault'} · Auth: HERMES_DASHBOARD_SESSION_TOKEN`
                })
              ]
            })
          : null,

        // New Memory / Handoff form
        showNew
          ? jsxs('form', {
              onSubmit: handleSave,
              className: 'rounded-lg border p-4 flex flex-col gap-3',
              style: {
                borderColor: 'rgba(168, 85, 247, 0.35)',
                background: 'rgba(124, 58, 237, 0.06)'
              },
              children: [
                jsxs('div', {
                  className: 'flex items-center gap-2',
                  children: [
                    jsx(Button, {
                      type: 'button',
                      size: 'sm',
                      variant: newMode === 'memory' ? 'default' : 'outline',
                      onClick: () => setNewMode('memory'),
                      children: 'Memory'
                    }),
                    jsx(Button, {
                      type: 'button',
                      size: 'sm',
                      variant: newMode === 'handoff' ? 'default' : 'outline',
                      onClick: () => setNewMode('handoff'),
                      children: 'Handoff'
                    })
                  ]
                }),
                jsxs('div', {
                  className: 'grid grid-cols-1 gap-2 sm:grid-cols-2 md:grid-cols-4',
                  children: [
                    newMode === 'memory'
                      ? jsx(Input, {
                          placeholder: 'Title',
                          required: true,
                          value: formTitle,
                          onChange: e => setFormTitle(e.target.value)
                        })
                      : null,
                    jsx(Input, {
                      placeholder: 'Project (e.g. global, myapp)',
                      value: formProject,
                      onChange: e => setFormProject(e.target.value)
                    }),
                    newMode === 'memory'
                      ? jsxs('select', {
                          className: 'h-9 rounded-md border border-input bg-background px-2.5 text-sm',
                          value: formKind,
                          onChange: e => setFormKind(e.target.value),
                          children: ['fact', 'decision', 'preference', 'procedure', 'episode', 'handoff'].map(k =>
                            jsx('option', { value: k, children: k }, k)
                          )
                        })
                      : null,
                    jsx(Input, {
                      placeholder: 'Tags (comma-separated)',
                      value: formTags,
                      onChange: e => setFormTags(e.target.value)
                    })
                  ]
                }),
                jsx(Textarea, {
                  rows: 4,
                  required: true,
                  placeholder:
                    newMode === 'handoff'
                      ? 'Handoff summary for Hermes or external AI tools…'
                      : 'Memory content (secrets are redacted automatically)…',
                  value: formContent,
                  onChange: e => setFormContent(e.target.value)
                }),
                newMode === 'handoff'
                  ? jsx(Textarea, {
                      rows: 2,
                      placeholder: 'Next steps (one per line, optional)',
                      value: formNextSteps,
                      onChange: e => setFormNextSteps(e.target.value)
                    })
                  : null,
                jsx('div', {
                  className: 'flex justify-end',
                  children: jsx(Button, {
                    type: 'submit',
                    size: 'sm',
                    disabled: saving,
                    style: { background: '#7c3aed', color: '#ffffff' },
                    children: saving ? 'Saving…' : 'Save to Cortex'
                  })
                })
              ]
            })
          : null,

        // Search & filters toolbar
        jsxs('form', {
          onSubmit: handleSearch,
          className: 'flex flex-wrap items-center gap-2',
          children: [
            jsx('div', {
              className: 'min-w-[240px] flex-1',
              children: jsx(Input, {
                placeholder: 'Search shared memories (FTS5 + semantic TEI)…',
                value: searchInput,
                onChange: e => setSearchInput(e.target.value)
              })
            }),
            jsxs('select', {
              className: 'h-9 rounded-md border border-input bg-background px-2.5 text-xs',
              value: projectFilter,
              onChange: e => setProjectFilter(e.target.value),
              children: [
                jsx('option', { value: '', children: 'All projects' }),
                ...projects.map(p =>
                  jsx('option', { value: p.project, children: `${p.project} (${p.count})` }, p.project)
                )
              ]
            }),
            jsxs('select', {
              className: 'h-9 rounded-md border border-input bg-background px-2.5 text-xs',
              value: kindFilter,
              onChange: e => setKindFilter(e.target.value),
              children: [
                jsx('option', { value: '', children: 'All kinds' }),
                ...['fact', 'decision', 'preference', 'handoff', 'procedure', 'episode'].map(k =>
                  jsx('option', { value: k, children: k }, k)
                )
              ]
            }),
            jsxs('select', {
              className: 'h-9 rounded-md border border-input bg-background px-2.5 text-xs',
              value: sourceFilter,
              onChange: e => setSourceFilter(e.target.value),
              children: [
                jsx('option', { value: '', children: 'All sources' }),
                ...sources.map(s =>
                  jsx('option', { value: s.source, children: `${s.source} (${s.count})` }, s.source)
                )
              ]
            }),
            jsx(Button, {
              type: 'submit',
              size: 'sm',
              style: { background: '#7c3aed', color: '#ffffff' },
              children: 'Search'
            }),
            jsx(Button, { type: 'button', size: 'sm', variant: 'outline', onClick: handleReset, children: 'Reset' })
          ]
        }),

        // Error / Loading / Empty / List
        listQuery.isError
          ? jsx(ErrorState, {
              title: 'Could not load Cortex memories',
              message: String(listQuery.error?.message || listQuery.error || 'Unknown error'),
              onRetry: refreshAll
            })
          : listQuery.isLoading
            ? jsx('div', {
                className: 'py-10 text-center text-sm text-(--ui-text-tertiary)',
                children: 'Loading shared memories…'
              })
            : items.length === 0
              ? jsx(EmptyState, {
                  title: 'No memories matched',
                  description: 'Save a memory here, let Hermes record one, or connect an external AI tool via MCP.'
                })
              : jsx('div', {
                  className: 'flex flex-col gap-3',
                  children: items.map(m =>
                    jsxs(
                      'article',
                      {
                        className: 'rounded-lg border p-4 flex flex-col gap-2',
                        style: {
                          borderColor: 'rgba(168, 85, 247, 0.24)',
                          background: 'rgba(124, 58, 237, 0.04)'
                        },
                        children: [
                          jsxs('div', {
                            className: 'flex flex-wrap items-center justify-between gap-2',
                            children: [
                              jsxs('div', {
                                className: 'flex flex-wrap items-center gap-1.5',
                                children: [
                                  jsx(Badge, {
                                    style: { background: 'rgba(168, 85, 247, 0.22)', color: '#e9d5ff' },
                                    children: m.kind
                                  }),
                                  jsx(Badge, { variant: 'outline', children: m.source }),
                                  jsx(Badge, { variant: 'secondary', children: m.project }),
                                  typeof m._sim === 'number'
                                    ? jsx(Badge, {
                                        style: { background: 'rgba(16, 185, 129, 0.2)', color: '#6ee7b7' },
                                        children: `sim ${m._sim.toFixed(2)}`
                                      })
                                    : null
                                ]
                              }),
                              jsx('span', {
                                className: 'font-mono text-[11px] text-(--ui-text-tertiary)',
                                children: formatDate(m.updated_at)
                              })
                            ]
                          }),
                          jsx('h3', { className: 'text-sm font-semibold', children: m.title }),
                          jsx('pre', {
                            className: 'whitespace-pre-wrap break-words font-sans text-xs leading-relaxed text-(--ui-text-secondary)',
                            children: m.content
                          }),
                          jsxs('div', {
                            className: 'flex flex-wrap items-center justify-between gap-2 pt-1',
                            children: [
                              jsx('div', {
                                className: 'flex flex-wrap gap-1.5',
                                children: (m.tags || []).map(tag =>
                                  jsx(
                                    'span',
                                    {
                                      className: 'font-mono text-[11px]',
                                      style: { color: '#c084fc' },
                                      children: `#${tag}`
                                    },
                                    tag
                                  )
                                )
                              }),
                              jsx('span', {
                                className: 'font-mono text-[11px] text-(--ui-text-quaternary)',
                                children: m.id
                              })
                            ]
                          })
                        ]
                      },
                      m.id
                    )
                  )
                })
      ]
    })
  })
}

export default {
  id: ID,
  name: 'Hermes Cortex',
  description: 'Shared bidirectional memory between Hermes Agent and external AI tools.',
  register(ctx) {
    ctx.registerMany([
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: '/cortex' },
        render: () => jsx(CortexPage, { rest: ctx.rest })
      },
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        order: 55,
        data: { codicon: 'database', label: 'Cortex', path: '/cortex' }
      },
      {
        id: 'open',
        area: PALETTE_AREA,
        data: {
          id: 'hermes-cortex.open',
          label: 'Open Hermes Cortex',
          keywords: ['cortex', 'memory', 'shared', 'handoff', 'mcp'],
          run: () => host.navigate('/cortex')
        }
      }
    ])
  }
}
