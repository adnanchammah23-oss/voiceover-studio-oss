import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  FolderOpen,
  Globe,
  KeyRound,
  Link as LinkIcon,
  Loader2,
  PlayCircle,
  Plus,
  RefreshCw,
  RotateCcw,
  Settings,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  Upload,
  Users,
  X,
} from 'lucide-react'
import { SpeakerCard } from './components/SpeakerCard'
import { SyncedPlayer } from './components/SyncedPlayer'
import type { DefaultVoice, Project, ProjectDetail, SavedVoice, Speaker, StockVoice } from './types'

const STAGE_LABELS: Record<string, string> = {
  queued: 'Queued...',
  verifying_key: 'Verifying Deepgram API key...',
  downloading: 'Downloading video (direct -> geo-proxy fallback)...',
  extracting_audio: 'Extracting audio tracks...',
  transcribing: 'Transcribing & diarizing speakers (Deepgram Nova-3)...',
  extracting_voice_samples: 'Extracting cleanest speaker clips (up to 24s)...',
  translating: 'Translating Portuguese -> English...',
  ready_for_review: 'Ready — review speakers & generate voiceover',
  preparing_voices: 'Preparing voices...',
  synthesizing: 'Synthesizing voiceovers...',
  mixing_audio: 'Building synced voiceover track...',
  completed: 'Completed',
  error: 'Error',
}

function fmtShort(sec: number): string {
  const s = Math.max(0, Math.floor(sec))
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${m}:${String(r).padStart(2, '0')}`
}

export function App() {
  const [projects, setProjects] = useState<Project[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(() => {
    const hash = window.location.hash.match(/^#project=([a-zA-Z0-9_-]+)/)
    return hash?.[1] || localStorage.getItem('vs_selected_project') || null
  })
  const [detail, setDetail] = useState<ProjectDetail | null>(null)
  const [curatedVoices, setCuratedVoices] = useState<StockVoice[]>([])
  const [defaultVoices, setDefaultVoices] = useState<DefaultVoice[]>([])
  const [savedVoices, setSavedVoices] = useState<SavedVoice[]>([])
  const [envHasDg, setEnvHasDg] = useState(false)
  const [envHasFish, setEnvHasFish] = useState(false)

  // Settings persisted locally in browser
  const [deepgramKey, setDeepgramKey] = useState(() => localStorage.getItem('vs_dg_key') || '')
  const [fishKey, setFishKey] = useState(() => localStorage.getItem('vs_fish_key') || '')
  const [proxyUrl, setProxyUrl] = useState(() => localStorage.getItem('vs_proxy_url') || '')
  const [alwaysProxy, setAlwaysProxy] = useState(() => localStorage.getItem('vs_always_proxy') === '1')
  const [showSettings, setShowSettings] = useState(false)
  const [keyCheckStatus, setKeyCheckStatus] = useState<{
    deepgram?: { valid: boolean; message: string }
    fish?: { valid: boolean; message: string }
  } | null>(null)
  const [checkingKeys, setCheckingKeys] = useState(false)

  // New project form + upload preflight & progress
  const [urlInput, setUrlInput] = useState('')
  const [sourceLang, setSourceLang] = useState('pt')
  const [submitting, setSubmitting] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<number | null>(null)
  const [selectedFileMeta, setSelectedFileMeta] = useState<{
    file: File
    sizeText: string
    durationSec: number | null
  } | null>(null)
  const [isDragging, setIsDragging] = useState(false)
  const [isOffline, setIsOffline] = useState(() => !navigator.onLine)
  const [formError, setFormError] = useState<string | null>(null)
  const [loadingDemo, setLoadingDemo] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [undoingMerge, setUndoingMerge] = useState(false)
  const [addingSpeaker, setAddingSpeaker] = useState(false)
  const [bulkBusy, setBulkBusy] = useState(false)
  const [startFromInput, setStartFromInput] = useState('0:00')
  const lastSyncedStartRef = useRef<string>('')
  const [visibleLimit, setVisibleLimit] = useState(80)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  // Player sync state (nonce guarantees repeat clicks on same row always seek)
  const [currentTime, setCurrentTime] = useState(0)
  const [seekRequest, setSeekRequest] = useState<{ time: number; nonce: number } | null>(null)
  const seekNonceRef = useRef(0)

  const selectProject = useCallback((id: string | null) => {
    setSelectedId(id)
    if (id) {
      localStorage.setItem('vs_selected_project', id)
      window.history.replaceState(null, '', `#project=${id}`)
    } else {
      localStorage.removeItem('vs_selected_project')
      window.history.replaceState(null, '', window.location.pathname)
    }
  }, [])

  const requestSeek = useCallback((time: number) => {
    seekNonceRef.current += 1
    setSeekRequest({ time, nonce: seekNonceRef.current })
  }, [])

  const saveSettings = () => {
    localStorage.setItem('vs_dg_key', deepgramKey.trim())
    localStorage.setItem('vs_fish_key', fishKey.trim())
    localStorage.setItem('vs_proxy_url', proxyUrl.trim())
    localStorage.setItem('vs_always_proxy', alwaysProxy ? '1' : '0')
    setShowSettings(false)
  }

  const validateKeys = async () => {
    setCheckingKeys(true)
    setKeyCheckStatus(null)
    try {
      const resp = await fetch('/api/keys/validate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          deepgram_api_key: deepgramKey.trim() || null,
          fish_api_key: fishKey.trim() || null,
        }),
      })
      if (resp.ok) {
        const data = await resp.json()
        setKeyCheckStatus(data)
      }
    } finally {
      setCheckingKeys(false)
    }
  }

  const fetchProjects = useCallback(async () => {
    const resp = await fetch('/api/projects')
    if (resp.ok) {
      const list: Project[] = await resp.json()
      setProjects(list)
      if (selectedId && !list.some((p) => p.id === selectedId)) {
        selectProject(null)
      }
    }
  }, [selectedId, selectProject])

  const fetchDetail = useCallback(async (id: string) => {
    const resp = await fetch(`/api/projects/${id}`)
    if (resp.ok) {
      const data: ProjectDetail = await resp.json()
      setDetail(data)
      const startKey = `${data.project.id}:${data.project.start_from_seconds ?? 0}`
      if (lastSyncedStartRef.current !== startKey) {
        lastSyncedStartRef.current = startKey
        const sec = Math.max(0, Math.round(data.project.start_from_seconds ?? 0))
        const m = Math.floor(sec / 60)
        const s = sec % 60
        setStartFromInput(`${m}:${s.toString().padStart(2, '0')}`)
      }
      // Reconcile project list badge immediately so list never stays stale
      setProjects((prev) =>
        prev.some((p) => p.id === data.project.id)
          ? prev.map((p) => (p.id === data.project.id ? data.project : p))
          : [data.project, ...prev],
      )
    } else if (resp.status === 404) {
      selectProject(null)
      setDetail(null)
    }
  }, [selectProject])

  // Auto-reconcile when browser comes back online
  useEffect(() => {
    const onOffline = () => setIsOffline(true)
    const onOnline = () => {
      setIsOffline(false)
      fetchProjects()
      if (selectedId) fetchDetail(selectedId)
    }
    window.addEventListener('offline', onOffline)
    window.addEventListener('online', onOnline)
    return () => {
      window.removeEventListener('offline', onOffline)
      window.removeEventListener('online', onOnline)
    }
  }, [fetchProjects, fetchDetail, selectedId])

  const fetchVoiceDefaults = useCallback(async () => {
    try {
      const resp = await fetch('/api/voices/defaults')
      if (resp.ok) {
        const d = await resp.json()
        setDefaultVoices(d.defaults || [])
        setSavedVoices(d.saved_voices || [])
      }
    } catch {
      // ignore
    }
  }, [])

  const handleSaveDefaultVoice = async (slotIndex: number, voiceId: string, voiceName: string) => {
    const resp = await fetch(`/api/voices/defaults/${slotIndex}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ voice_id: voiceId, voice_name: voiceName, voice_mode: 'stock' }),
    })
    if (resp.ok) {
      const d = await resp.json()
      setDefaultVoices(d.defaults || [])
    }
  }

  const handleSaveSpeakerPreset = async (speakerId: string, name: string, setDefaultSlot: number | null) => {
    if (!detail) return
    const resp = await fetch('/api/voices/saved', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        project_id: detail.project.id,
        speaker_id: speakerId,
        name,
        also_set_default_slot: setDefaultSlot,
      }),
    })
    if (resp.ok) {
      const d = await resp.json()
      setSavedVoices(d.saved_voices || [])
      setDefaultVoices(d.defaults || [])
    }
  }

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then((d) => {
        setCuratedVoices(d.curated_stock_voices || [])
        setEnvHasDg(Boolean(d.has_env_deepgram_key))
        setEnvHasFish(Boolean(d.has_env_fish_key))
      })
      .catch(() => {})
    fetchVoiceDefaults()
    fetchProjects()
  }, [fetchProjects, fetchVoiceDefaults])

  useEffect(() => {
    if (!selectedId) {
      setDetail(null)
      return
    }
    const savedPos = parseFloat(localStorage.getItem(`vs_pos_${selectedId}`) || '0')
    setCurrentTime(Number.isFinite(savedPos) ? savedPos : 0)
    setSeekRequest(savedPos > 0.2 ? { time: savedPos, nonce: ++seekNonceRef.current } : null)
    setVisibleLimit(80)
    fetchDetail(selectedId)
  }, [selectedId, fetchDetail])

  const handlePlayerTimeUpdate = useCallback(
    (t: number) => {
      setCurrentTime(t)
      if (selectedId && t > 0) {
        localStorage.setItem(`vs_pos_${selectedId}`, t.toFixed(1))
      }
    },
    [selectedId],
  )

  // Poll active jobs
  useEffect(() => {
    if (!detail) return
    const st = detail.project.status
    if (st === 'queued' || st === 'processing' || st === 'synthesizing') {
      const timer = setInterval(() => {
        fetchDetail(detail.project.id)
        fetchProjects()
      }, 1500)
      return () => clearInterval(timer)
    }
  }, [detail, fetchDetail, fetchProjects])

  const handleCreateDemo = async () => {
    setLoadingDemo(true)
    setFormError(null)
    try {
      const resp = await fetch('/api/projects/demo', { method: 'POST' })
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}))
        throw new Error(err.detail || 'Could not create demo project')
      }
      const data: ProjectDetail = await resp.json()
      await fetchProjects()
      selectProject(data.project.id)
      setDetail(data)
    } catch (e: unknown) {
      setFormError(e instanceof Error ? e.message : 'Demo creation failed')
    } finally {
      setLoadingDemo(false)
    }
  }

  const handleSubmitUrl = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!urlInput.trim()) return
    if (!deepgramKey.trim() && !envHasDg) {
      setFormError('Add your Deepgram API key in Settings first (or click Try 4-Speaker Demo — no key needed).')
      setShowSettings(true)
      return
    }
    setSubmitting(true)
    setFormError(null)
    try {
      const resp = await fetch('/api/projects/from-url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: urlInput.trim(),
          source_lang: sourceLang,
          target_lang: 'en',
          deepgram_api_key: deepgramKey.trim() || null,
          proxy_url: proxyUrl.trim() || null,
          always_use_proxy: alwaysProxy,
        }),
      })
      const data = await resp.json().catch(() => ({ detail: 'Request failed' }))
      if (!resp.ok) throw new Error(data.detail || 'Could not start URL job')
      setUrlInput('')
      await fetchProjects()
      selectProject(data.project.id)
    } catch (e: unknown) {
      setFormError(e instanceof Error ? e.message : 'Failed to start URL job')
    } finally {
      setSubmitting(false)
    }
  }

  const inspectSelectedFile = (file: File) => {
    const sizeMB = file.size / (1024 * 1024)
    const sizeText = sizeMB >= 1024 ? `${(sizeMB / 1024).toFixed(2)} GB` : `${sizeMB.toFixed(1)} MB`
    setSelectedFileMeta({ file, sizeText, durationSec: null })
    setFormError(null)
    const objUrl = URL.createObjectURL(file)
    const probe = document.createElement('video')
    probe.preload = 'metadata'
    probe.onloadedmetadata = () => {
      const dur = Number.isFinite(probe.duration) ? probe.duration : null
      setSelectedFileMeta((prev) => (prev && prev.file === file ? { ...prev, durationSec: dur } : prev))
      URL.revokeObjectURL(objUrl)
    }
    probe.onerror = () => URL.revokeObjectURL(objUrl)
    probe.src = objUrl
  }

  const handleUploadFile = async (file: File) => {
    if (!deepgramKey.trim() && !envHasDg) {
      setFormError('Add your Deepgram API key in Settings first (or click Try 4-Speaker Demo — no key needed).')
      setShowSettings(true)
      return
    }
    setSubmitting(true)
    setUploadProgress(0)
    setFormError(null)
    try {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('source_lang', sourceLang)
      fd.append('target_lang', 'en')
      fd.append('deepgram_api_key', deepgramKey.trim())

      const data = await new Promise<{ project: Project }>((resolve, reject) => {
        const xhr = new XMLHttpRequest()
        xhr.open('POST', '/api/projects/from-upload')
        xhr.upload.onprogress = (ev) => {
          if (ev.lengthComputable) {
            setUploadProgress(Math.round((ev.loaded / ev.total) * 100))
          }
        }
        xhr.onload = () => {
          try {
            const parsed = JSON.parse(xhr.responseText || '{}')
            if (xhr.status >= 200 && xhr.status < 300) {
              resolve(parsed)
            } else {
              reject(new Error(parsed.detail || `Upload failed (HTTP ${xhr.status})`))
            }
          } catch {
            reject(new Error(`Upload failed (HTTP ${xhr.status})`))
          }
        }
        xhr.onerror = () => reject(new Error('Network error during upload. Check your connection and retry.'))
        xhr.send(fd)
      })
      setSelectedFileMeta(null)
      await fetchProjects()
      selectProject(data.project.id)
    } catch (e: unknown) {
      setFormError(e instanceof Error ? e.message : 'Upload failed')
    } finally {
      setSubmitting(false)
      setUploadProgress(null)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleAddSpeaker = async () => {
    if (!detail) return
    setAddingSpeaker(true)
    try {
      const resp = await fetch(`/api/projects/${detail.project.id}/speakers`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ label: `Speaker ${detail.speakers.length + 1}`, voice_mode: 'stock' }),
      })
      if (resp.ok) {
        const updated: ProjectDetail = await resp.json()
        setDetail(updated)
      }
    } finally {
      setAddingSpeaker(false)
    }
  }

  const handleReassignUtteranceSpeaker = async (utteranceId: string, speakerId: string) => {
    if (!detail) return
    await fetch(`/api/projects/${detail.project.id}/utterances/${utteranceId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ speaker_id: speakerId }),
    })
    await fetchDetail(detail.project.id)
  }

  const handleRetryProject = async () => {
    if (!detail) return
    setRetrying(true)
    setFormError(null)
    try {
      const resp = await fetch(`/api/projects/${detail.project.id}/retry`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          deepgram_api_key: deepgramKey.trim() || null,
          fish_api_key: fishKey.trim() || null,
          proxy_url: proxyUrl.trim() || null,
          always_use_proxy: alwaysProxy,
        }),
      })
      const data = await resp.json().catch(() => ({ detail: 'Retry failed' }))
      if (!resp.ok) {
        setFormError(data.detail || 'Retry failed')
        setShowSettings(true)
        return
      }
      await fetchDetail(detail.project.id)
      await fetchProjects()
    } finally {
      setRetrying(false)
    }
  }

  const handleUpdateSpeaker = async (speakerId: string, patch: Partial<Speaker>) => {
    if (!detail) return
    await fetch(`/api/projects/${detail.project.id}/speakers/${speakerId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    })
    await fetchDetail(detail.project.id)
  }

  const handleMergeSpeakers = async (sourceId: string, targetId: string) => {
    if (!detail) return
    const resp = await fetch(`/api/projects/${detail.project.id}/speakers/merge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_speaker_id: sourceId, target_speaker_id: targetId }),
    })
    if (resp.ok) {
      const updated: ProjectDetail = await resp.json()
      setDetail(updated)
    }
  }

  const handleUndoMerge = async () => {
    if (!detail) return
    setUndoingMerge(true)
    try {
      const resp = await fetch(`/api/projects/${detail.project.id}/speakers/undo-merge`, {
        method: 'POST',
      })
      if (resp.ok) {
        const updated: ProjectDetail = await resp.json()
        setDetail(updated)
      }
    } finally {
      setUndoingMerge(false)
    }
  }

  const handleBulkVoiceMode = async (voiceMode: 'clone' | 'stock') => {
    if (!detail) return
    setBulkBusy(true)
    try {
      const resp = await fetch(`/api/projects/${detail.project.id}/speakers/bulk-mode`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voice_mode: voiceMode, include_background: false }),
      })
      if (resp.ok) {
        const updated: ProjectDetail = await resp.json()
        setDetail(updated)
      }
    } finally {
      setBulkBusy(false)
    }
  }

  const handleConsolidateSpeakers = async () => {
    if (!detail) return
    setBulkBusy(true)
    try {
      const resp = await fetch(`/api/projects/${detail.project.id}/speakers/consolidate?max_main=5`, {
        method: 'POST',
      })
      if (resp.ok) {
        const updated: ProjectDetail = await resp.json()
        setDetail(updated)
      }
    } finally {
      setBulkBusy(false)
    }
  }

  const handleUpdateUtterance = async (utteranceId: string, translatedText: string) => {
    if (!detail) return
    await fetch(`/api/projects/${detail.project.id}/utterances/${utteranceId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ translated_text: translatedText }),
    })
    await fetchDetail(detail.project.id)
  }

  const parseStartFromSeconds = (raw: string): number => {
    const clean = raw.trim()
    if (!clean) return 0
    const parts = clean.split(':').map((p) => Number(p))
    if (parts.some((n) => !Number.isFinite(n) || n < 0)) return 0
    if (parts.length === 1) return parts[0] * 60
    if (parts.length === 2) return parts[0] * 60 + parts[1]
    if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0
  }

  const handleSynthesize = async (force = false) => {
    if (!detail) return
    const isDemo = detail.project.is_demo === 1
    if (!isDemo && !fishKey.trim() && !envHasFish) {
      setFormError('Add your Fish Audio API key in Settings to generate voiceovers (uses s2.1-pro-free).')
      setShowSettings(true)
      return
    }
    setFormError(null)
    const startSec = parseStartFromSeconds(startFromInput)
    const resp = await fetch(`/api/projects/${detail.project.id}/synthesize`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        fish_api_key: fishKey.trim() || null,
        force_regenerate: force,
        start_from_seconds: startSec,
      }),
    })
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({ detail: 'Could not start synthesis' }))
      setFormError(data.detail || 'Could not start synthesis')
      return
    }
    await fetchDetail(detail.project.id)
  }

  const handleDeleteProject = async (id: string) => {
    await fetch(`/api/projects/${id}`, { method: 'DELETE' })
    if (selectedId === id) {
      selectProject(null)
      setDetail(null)
    }
    await fetchProjects()
  }

  const speakerById = React.useMemo(() => {
    const m: Record<string, Speaker> = {}
    for (const s of detail?.speakers || []) m[s.id] = s
    return m
  }, [detail?.speakers])

  const dgReady = Boolean(deepgramKey.trim() || envHasDg)
  const fishReady = Boolean(fishKey.trim() || envHasFish)

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col overflow-x-hidden">
      {/* Top Bar */}
      <header className="border-b border-slate-800/80 bg-slate-950/90 backdrop-blur sticky top-0 z-30">
        <div className="max-w-7xl mx-auto px-4 py-3 flex items-center justify-between gap-3 flex-wrap">
          <button
            onClick={() => selectProject(null)}
            className="flex items-center gap-2.5 text-left cursor-pointer shrink-0"
          >
            <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-indigo-500 to-emerald-500 flex items-center justify-center shadow-lg shadow-indigo-500/20">
              <Sparkles className="w-4 h-4 text-white" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-tight text-white">Voiceover Studio</h1>
              <p className="text-[11px] text-slate-400">Multi-Speaker PT → EN Dubbing · Up to 4 Hours</p>
            </div>
          </button>

          <div className="flex items-center gap-2 flex-wrap">
            <span className="hidden md:inline-flex items-center gap-1.5 text-[11px] px-2.5 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-300">
              <ShieldCheck className="w-3.5 h-3.5" />
              Models (Nova-3 + Fish s2.1-pro-free)
            </span>

            <button
              onClick={() => {
                setKeyCheckStatus(null)
                setShowSettings(true)
              }}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-xs font-medium text-slate-200 transition cursor-pointer"
            >
              <Settings className="w-3.5 h-3.5" />
              <span>API Keys & Geo-Proxy</span>
              <span
                className={`w-2 h-2 rounded-full ${dgReady && fishReady ? 'bg-emerald-400' : 'bg-amber-400'}`}
                title={dgReady && fishReady ? 'Keys configured' : 'API keys needed for real videos'}
              />
            </button>

            {selectedId && (
              <button
                onClick={() => selectProject(null)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white transition cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                New Video
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 py-6 min-w-0">
        {isOffline && (
          <div className="mb-4 rounded-xl border border-amber-500/40 bg-amber-950/40 px-4 py-2.5 flex items-center justify-between gap-3 text-xs text-amber-200">
            <span className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
              You are offline. Your projects will automatically refresh as soon as connectivity returns.
            </span>
          </div>
        )}
        {formError && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-950/40 px-4 py-3 flex items-start justify-between gap-3">
            <div className="flex items-start gap-2.5 text-xs text-rose-200 min-w-0">
              <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
              <span className="break-words">{formError}</span>
            </div>
            <button onClick={() => setFormError(null)} className="text-rose-300 hover:text-white cursor-pointer shrink-0">
              <X className="w-4 h-4" />
            </button>
          </div>
        )}

        {/* Home / Ingest View */}
        {!selectedId && (
          <div className="space-y-8">
            <div className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900 via-slate-900 to-indigo-950/40 p-6 md:p-8 space-y-6">
              <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div className="space-y-1.5 max-w-2xl">
                  <h2 className="text-xl md:text-2xl font-bold text-white">
                    Dub Portuguese Videos into Natural Multi-Speaker English
                  </h2>
                  <p className="text-sm text-slate-300">
                    Paste a YouTube link or upload a file (up to 4 hours / 4 GB). Identifies 4–5 speakers with
                    Deepgram Nova-3, uses authorized voice samples or stock voices from Fish Audio, and plays back with smooth auto-ducking.
                  </p>
                </div>

                <button
                  onClick={handleCreateDemo}
                  disabled={loadingDemo}
                  className="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-sm font-semibold text-white shadow-lg shadow-emerald-600/20 transition cursor-pointer shrink-0"
                >
                  {loadingDemo ? <Loader2 className="w-4 h-4 animate-spin" /> : <PlayCircle className="w-4 h-4" />}
                  Try 4-Speaker Demo (No Keys)
                </button>
              </div>

              {/* URL + Upload Controls */}
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                <form
                  onSubmit={handleSubmitUrl}
                  className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-3 min-w-0"
                >
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <label className="text-xs font-semibold uppercase tracking-wide text-slate-300 flex items-center gap-1.5">
                      <LinkIcon className="w-3.5 h-3.5 text-indigo-400" />
                      Paste Video URL (YouTube, Vimeo, Podcast)
                    </label>
                    <select
                      value={sourceLang}
                      onChange={(e) => setSourceLang(e.target.value)}
                      className="bg-slate-900 border border-slate-700 rounded-md px-2 py-1 text-xs text-slate-200"
                    >
                      <option value="pt">Source: Portuguese (PT)</option>
                      <option value="pt-BR">Source: Portuguese (Brazil)</option>
                      <option value="auto">Source: Auto-detect</option>
                      <option value="es">Source: Spanish</option>
                      <option value="fr">Source: French</option>
                    </select>
                  </div>

                  <div className="flex gap-2">
                    <input
                      type="url"
                      required
                      value={urlInput}
                      onChange={(e) => setUrlInput(e.target.value)}
                      placeholder="https://www.youtube.com/watch?v=..."
                      className="flex-1 min-w-0 bg-slate-900 border border-slate-700 focus:border-indigo-500 outline-none rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500"
                    />
                    <button
                      type="submit"
                      disabled={submitting}
                      className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-sm font-semibold text-white inline-flex items-center gap-1.5 transition cursor-pointer shrink-0"
                    >
                      {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Analyze'}
                    </button>
                  </div>

                  <div className="flex items-center justify-between text-[11px] text-slate-400 flex-wrap gap-2">
                    <span className="flex items-center gap-1">
                      <Globe className="w-3.5 h-3.5 text-emerald-400" />
                      Geo-blocked YouTube?{' '}
                      <button
                        type="button"
                        onClick={() => setShowSettings(true)}
                        className="text-indigo-400 hover:underline cursor-pointer"
                      >
                        {proxyUrl ? 'Proxy configured' : 'Configure optional SOCKS5/HTTP proxy'}
                      </button>
                    </span>
                    <span className="text-slate-500">Keys validated before download</span>
                  </div>
                </form>

                <div
                  onDragOver={(e) => {
                    e.preventDefault()
                    setIsDragging(true)
                  }}
                  onDragLeave={() => setIsDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault()
                    setIsDragging(false)
                    const f = e.dataTransfer.files?.[0]
                    if (f) inspectSelectedFile(f)
                  }}
                  className={`rounded-xl border border-dashed p-4 flex flex-col items-center justify-center text-center gap-2 transition ${
                    isDragging
                      ? 'border-indigo-400 bg-indigo-950/40'
                      : 'border-slate-700 bg-slate-950/50'
                  }`}
                >
                  <Upload className="w-6 h-6 text-indigo-400" />
                  <p className="text-xs font-medium text-slate-200">
                    Drop or Upload Local Video / Audio
                  </p>
                  <p className="text-[11px] text-slate-400">
                    MP4, MOV, MKV, WebM, MP3, WAV, M4A · up to 4 hours / 4 GB
                  </p>
                  {!dgReady && (
                    <p className="text-[11px] text-amber-300/90">
                      Requires a Deepgram API key (or try the keyless Demo)
                    </p>
                  )}
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".mp4,.mov,.mkv,.webm,.m4v,.mp3,.wav,.m4a,.ogg,.flac,.aac,video/*,audio/*"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0]
                      if (f) inspectSelectedFile(f)
                    }}
                  />
                  {selectedFileMeta ? (
                    <div className="w-full bg-slate-900/90 border border-slate-700 rounded-lg p-2.5 text-left space-y-2">
                      <p className="text-xs font-medium text-white break-all">{selectedFileMeta.file.name}</p>
                      <p className="text-[11px] text-slate-400">
                        Size: {selectedFileMeta.sizeText}
                        {selectedFileMeta.durationSec != null &&
                          ` · Duration: ${fmtShort(selectedFileMeta.durationSec)}`}
                      </p>
                      {uploadProgress !== null && (
                        <div className="space-y-1">
                          <div className="flex justify-between text-[11px] text-indigo-300">
                            <span>Uploading...</span>
                            <span className="font-mono">{uploadProgress}%</span>
                          </div>
                          <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                            <div
                              className="h-full bg-indigo-500 transition-all"
                              style={{ width: `${uploadProgress}%` }}
                            />
                          </div>
                        </div>
                      )}
                      <div className="flex gap-1.5">
                        <button
                          onClick={() => handleUploadFile(selectedFileMeta.file)}
                          disabled={submitting}
                          className="flex-1 px-2.5 py-1.5 rounded-md bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-xs font-semibold text-white cursor-pointer"
                        >
                          {submitting ? 'Uploading...' : 'Upload & Analyze'}
                        </button>
                        <button
                          onClick={() => setSelectedFileMeta(null)}
                          disabled={submitting}
                          className="px-2 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-xs text-slate-300 cursor-pointer"
                        >
                          Clear
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button
                      onClick={() => fileInputRef.current?.click()}
                      disabled={submitting}
                      className="mt-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-white cursor-pointer"
                    >
                      Choose File
                    </button>
                  )}
                </div>
              </div>
            </div>

            {/* Existing Projects */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
                  <FolderOpen className="w-4 h-4 text-indigo-400" />
                  Your Projects ({projects.length})
                </h3>
              </div>

              {projects.length === 0 ? (
                <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-8 text-center text-sm text-slate-400">
                  No projects yet. Click <strong className="text-emerald-300">Try 4-Speaker Demo (No Keys)</strong>{' '}
                  above to hear the spoken Portuguese→English demo right away, or paste a Portuguese video link.
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {projects.map((p) => (
                    <div
                      key={p.id}
                      onClick={() => selectProject(p.id)}
                      className="group rounded-xl border border-slate-800 hover:border-indigo-500/60 bg-slate-900/60 p-4 cursor-pointer transition flex flex-col justify-between gap-3 min-w-0"
                    >
                      <div className="space-y-1 min-w-0">
                        <div className="flex items-start justify-between gap-2">
                          <h4 className="text-sm font-semibold text-white line-clamp-2 break-words">{p.title}</h4>
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              handleDeleteProject(p.id)
                            }}
                            className="opacity-0 group-hover:opacity-100 text-slate-500 hover:text-rose-400 p-1 cursor-pointer shrink-0"
                            title="Delete project"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                        <p className="text-xs text-slate-400">
                          {p.source_lang.toUpperCase()} → {p.target_lang.toUpperCase()}
                          {p.duration > 0 ? ` · ${fmtShort(p.duration)}` : ''}
                          {p.is_demo ? ' · Demo' : ''}
                        </p>
                      </div>

                      <div className="flex items-center justify-between text-xs">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                            p.status === 'completed'
                              ? 'bg-emerald-500/15 text-emerald-300'
                              : p.status === 'failed'
                              ? 'bg-rose-500/15 text-rose-300'
                              : 'bg-indigo-500/15 text-indigo-300'
                          }`}
                        >
                          {p.mix_outdated ? 'Mix outdated' : p.status.replace(/_/g, ' ')}
                        </span>
                        <span className="text-indigo-400 group-hover:translate-x-0.5 transition">Open →</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {/* Project Workspace View */}
        {selectedId && detail && (
          <div className="space-y-5 min-w-0">
            {/* Project Header */}
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 pb-3 border-b border-slate-800 min-w-0">
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <h2 className="text-lg font-bold text-white truncate max-w-full">{detail.project.title}</h2>
                  {detail.project.is_demo === 1 && (
                    <span className="text-[11px] px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 shrink-0">
                      Demo Mode (Spoken Local Preview)
                    </span>
                  )}
                  {detail.project.proxy_used === 1 && (
                    <span className="text-[11px] px-2 py-0.5 rounded-full bg-indigo-500/15 text-indigo-300 shrink-0">
                      Downloaded via Geo-Proxy
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-400">
                  {detail.project.source_lang.toUpperCase()} → {detail.project.target_lang.toUpperCase()} ·{' '}
                  {detail.speakers.length} {detail.speakers.length === 1 ? 'speaker' : 'speakers'} ·{' '}
                  {detail.utterances.length} {detail.utterances.length === 1 ? 'turn' : 'turns'}
                </p>
              </div>

              <div className="flex items-center gap-2 flex-wrap shrink-0">
                {(detail.project.status === 'ready_for_review' || detail.project.status === 'completed') && (
                  <>
                    <label
                      className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-900 border border-slate-700 text-xs text-slate-300"
                      title="Skip intro: only generate English voiceover from this MM:SS timestamp onward"
                    >
                      <span className="text-[11px] text-slate-400">Start from</span>
                      <input
                        type="text"
                        value={startFromInput}
                        onChange={(e) => setStartFromInput(e.target.value)}
                        placeholder="0:00"
                        className="w-14 bg-slate-950 border border-slate-700 focus:border-indigo-500 rounded px-1.5 py-0.5 text-xs font-mono text-white outline-none text-center"
                      />
                    </label>
                    <button
                      onClick={() => handleSynthesize(false)}
                      className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold text-white transition cursor-pointer ${
                        detail.project.mix_outdated
                          ? 'bg-amber-600 hover:bg-amber-500 shadow-lg shadow-amber-600/20'
                          : 'bg-indigo-600 hover:bg-indigo-500'
                      }`}
                    >
                      <Sparkles className="w-3.5 h-3.5" />
                      {detail.project.has_voiceover
                        ? detail.project.is_demo === 1
                          ? 'Update Changed Voices (Demo — No Key)'
                          : 'Update Changed Voices'
                        : detail.project.is_demo === 1
                        ? 'Generate Voiceover (Demo — No Key)'
                        : 'Generate Voiceover'}
                    </button>
                    {detail.project.has_voiceover && (
                      <button
                        onClick={() => handleSynthesize(true)}
                        className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 transition cursor-pointer"
                        title="Regenerate every line from scratch"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        Rebuild All
                      </button>
                    )}
                  </>
                )}
              </div>
            </div>

            {/* Language Mismatch Warning */}
            {detail.project.language_warning && (
              <div className="rounded-xl border border-amber-500/40 bg-amber-950/30 px-4 py-3 text-xs text-amber-200 flex items-start gap-2.5">
                <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                <span>{detail.project.language_warning}</span>
              </div>
            )}

            {/* Stale Mix Warning */}
            {detail.project.mix_outdated &&
              detail.project.status !== 'synthesizing' &&
              detail.project.status !== 'processing' && (
                <div className="rounded-xl border border-amber-500/40 bg-amber-950/30 px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div className="flex items-start gap-2.5 text-xs text-amber-200">
                    <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                    <span>
                      <strong>Audio mix is outdated:</strong> {detail.project.pending_tts_count}{' '}
                      {detail.project.pending_tts_count === 1 ? 'turn has' : 'turns have'} voice, speaker, or text
                      changes not yet rendered. Export is paused until you update the voiceover.
                    </span>
                  </div>
                  <button
                    onClick={() => handleSynthesize(false)}
                    className="px-3 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-semibold cursor-pointer shrink-0"
                  >
                    Update Voiceover Now
                  </button>
                </div>
              )}

            {/* Progress Banner */}
            {(detail.project.status === 'queued' ||
              detail.project.status === 'processing' ||
              detail.project.status === 'synthesizing') && (
              <div className="rounded-xl border border-indigo-500/40 bg-indigo-950/30 p-4 space-y-2.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="flex items-center gap-2 font-medium text-indigo-200">
                    <Loader2 className="w-4 h-4 animate-spin text-indigo-400" />
                    {STAGE_LABELS[detail.project.stage] || detail.project.stage}
                  </span>
                  <span className="font-mono text-indigo-300">{Math.round(detail.project.progress * 100)}%</span>
                </div>
                <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
                  <div
                    className="h-full bg-gradient-to-r from-indigo-500 to-emerald-400 transition-all duration-300"
                    style={{ width: `${Math.max(5, Math.round(detail.project.progress * 100))}%` }}
                  />
                </div>
              </div>
            )}

            {/* Actionable Error Banner (with Fix Key + Retry buttons) */}
            {detail.project.status === 'failed' && (
              <div className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-4 space-y-3">
                <div className="flex items-start gap-2.5">
                  <AlertTriangle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
                  <div className="space-y-1 text-xs min-w-0">
                    <p className="font-semibold text-rose-200">Processing Stopped</p>
                    <p className="text-rose-200/90 break-words">
                      {detail.project.error || 'An unexpected error occurred.'}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2 flex-wrap pl-7">
                  <button
                    onClick={() => {
                      setKeyCheckStatus(null)
                      setShowSettings(true)
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-white cursor-pointer"
                  >
                    <KeyRound className="w-3.5 h-3.5" />
                    Fix API Keys / Proxy
                  </button>
                  <button
                    onClick={handleRetryProject}
                    disabled={retrying}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-xs font-semibold text-white cursor-pointer"
                  >
                    {retrying ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCcw className="w-3.5 h-3.5" />}
                    Retry
                  </button>
                </div>
              </div>
            )}

            {/* Main 2-Column Workspace */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start min-w-0">
              {/* Left: Player + Interactive Transcript */}
              <div className="lg:col-span-8 space-y-5 min-w-0">
                {detail.project.has_original_audio && (
                  <SyncedPlayer
                    project={detail.project}
                    speakers={detail.speakers}
                    utterances={detail.utterances}
                    currentTime={currentTime}
                    seekRequest={seekRequest}
                    onTimeUpdate={handlePlayerTimeUpdate}
                    onExported={() => fetchDetail(detail.project.id)}
                  />
                )}

                {/* Transcript Editor */}
                {detail.utterances.length > 0 && (
                  <div className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden min-w-0">
                    <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between gap-2 flex-wrap">
                      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-300">
                        Bilingual Transcript (Click any row to seek · Edit English inline)
                      </h3>
                      <span className="text-[11px] text-slate-500">
                        {detail.utterances.filter((u) => u.tts_status === 'done').length}/{detail.utterances.length}{' '}
                        voiced
                      </span>
                    </div>

                    <div className="divide-y divide-slate-800/70 max-h-[480px] overflow-y-auto">
                      {detail.utterances.slice(0, visibleLimit).map((u) => {
                        const sp = speakerById[u.speaker_id]
                        const isActive = currentTime >= u.start_time - 0.08 && currentTime <= u.end_time + 0.12
                        return (
                          <div
                            key={u.id}
                            onClick={() => requestSeek(u.start_time + 0.01)}
                            className={`px-4 py-3 transition cursor-pointer ${
                              isActive ? 'bg-indigo-500/15' : 'hover:bg-slate-800/40'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2 mb-1.5 flex-wrap">
                              <div className="flex items-center gap-2 min-w-0">
                                <span
                                  className="w-2.5 h-2.5 rounded-full shrink-0"
                                  style={{ backgroundColor: sp?.color || '#6366f1' }}
                                />
                                <select
                                  value={u.speaker_id}
                                  onClick={(e) => e.stopPropagation()}
                                  onChange={(e) => handleReassignUtteranceSpeaker(u.id, e.target.value)}
                                  className="bg-transparent hover:bg-slate-800 rounded px-1 py-0.5 text-xs font-semibold text-slate-200 outline-none cursor-pointer max-w-[180px] truncate"
                                  title="Reassign this line to another speaker"
                                >
                                  {detail.speakers.map((s) => (
                                    <option key={s.id} value={s.id} className="bg-slate-900">
                                      {s.label}
                                    </option>
                                  ))}
                                </select>
                                <span className="text-[11px] font-mono text-slate-500 shrink-0">
                                  {fmtShort(u.start_time)} – {fmtShort(u.end_time)}
                                </span>
                              </div>
                              <span
                                className={`text-[10px] px-1.5 py-0.5 rounded shrink-0 ${
                                  u.tts_status === 'done'
                                    ? 'bg-emerald-500/15 text-emerald-300'
                                    : 'bg-amber-500/15 text-amber-300'
                                }`}
                              >
                                {u.tts_status}
                              </span>
                            </div>

                            <textarea
                              value={u.translated_text}
                              rows={2}
                              onClick={(e) => e.stopPropagation()}
                              onChange={(e) => {
                                const val = e.target.value
                                setDetail((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        utterances: prev.utterances.map((item) =>
                                          item.id === u.id ? { ...item, translated_text: val } : item,
                                        ),
                                      }
                                    : prev,
                                )
                              }}
                              onBlur={(e) => {
                                handleUpdateUtterance(u.id, e.target.value)
                              }}
                              className="w-full bg-slate-950/60 border border-slate-800 focus:border-indigo-500 rounded-md px-2.5 py-1.5 text-sm text-white outline-none leading-snug resize-y"
                            />
                            <p className="text-xs text-slate-400 mt-1.5 italic leading-snug">{u.source_text}</p>
                          </div>
                        )
                      })}
                      {detail.utterances.length > visibleLimit && (
                        <div className="p-3 text-center">
                          <button
                            onClick={() => setVisibleLimit((n) => n + 80)}
                            className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 cursor-pointer"
                          >
                            Show next 80 turns ({detail.utterances.length - visibleLimit} remaining)
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>

              {/* Right: Speaker Review & Voice Assignment */}
              <div className="lg:col-span-4 space-y-3 min-w-0">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-300 flex items-center gap-1.5">
                    <Users className="w-3.5 h-3.5 text-indigo-400" />
                    Speakers ({detail.speakers.length})
                  </h3>
                  <div className="flex items-center gap-1.5">
                    {detail.project.can_undo_merge && (
                      <button
                        onClick={handleUndoMerge}
                        disabled={undoingMerge}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/40 text-[11px] font-medium text-amber-200 cursor-pointer"
                      >
                        <Undo2 className="w-3 h-3" />
                        Undo Merge
                      </button>
                    )}
                    <button
                      onClick={handleAddSpeaker}
                      disabled={addingSpeaker}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-[11px] font-medium text-slate-200 cursor-pointer"
                      title="Add a speaker so you can reassign transcript lines"
                    >
                      <Plus className="w-3 h-3" />
                      Add
                    </button>
                  </div>
                </div>

                {detail.speakers.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {detail.speakers.some((s) => s.ref_audio_path) && (
                      <button
                        onClick={() => handleBulkVoiceMode('clone')}
                        disabled={bulkBusy}
                        className="flex-1 min-w-[120px] px-2.5 py-1.5 rounded-lg bg-indigo-500/15 hover:bg-indigo-500/25 border border-indigo-500/40 text-[11px] font-medium text-indigo-200 transition cursor-pointer disabled:opacity-50"
                        title="Clone each main speaker's own voice in one click (Other Speakers stays on a shared background voice)"
                      >
                        Clone Main Speakers
                      </button>
                    )}
                    <button
                      onClick={() => handleBulkVoiceMode('stock')}
                      disabled={bulkBusy}
                      className="flex-1 min-w-[110px] px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-[11px] font-medium text-slate-200 transition cursor-pointer disabled:opacity-50"
                      title="Use Fish Audio library stock voices for all speakers"
                    >
                      Fish Library All
                    </button>
                    {detail.speakers.length > 6 && (
                      <button
                        onClick={handleConsolidateSpeakers}
                        disabled={bulkBusy}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-500/40 text-[11px] font-medium text-emerald-200 transition cursor-pointer disabled:opacity-50"
                        title="Keep top 5 speakers by talk time distinct and group everyone else into one background voice"
                      >
                        Keep Top 5 + Group Others
                      </button>
                    )}
                  </div>
                )}

                {detail.speakers.length === 0 ? (
                  <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs text-slate-400">
                    Speakers will appear here once diarization completes.
                  </div>
                ) : (
                  <div className="space-y-3 min-w-0">
                    {detail.speakers.map((sp) => (
                      <SpeakerCard
                        key={sp.id}
                        speaker={sp}
                        allSpeakers={detail.speakers}
                        curatedVoices={curatedVoices}
                        savedVoices={savedVoices}
                        defaultVoice={defaultVoices.find((d) => d.slot_index === sp.speaker_index)}
                        fishApiKey={fishKey}
                        onUpdate={handleUpdateSpeaker}
                        onMerge={handleMergeSpeakers}
                        onSaveDefault={handleSaveDefaultVoice}
                        onSavePreset={handleSaveSpeakerPreset}
                      />
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </main>

      {/* Settings Modal */}
      {showSettings && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="w-full max-w-lg rounded-2xl border border-slate-700 bg-slate-900 p-6 space-y-5 shadow-2xl max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-white flex items-center gap-2">
                <KeyRound className="w-4 h-4 text-indigo-400" />
                API Keys & Geo-Proxy
              </h3>
              <button onClick={() => setShowSettings(false)} className="text-slate-400 hover:text-white cursor-pointer">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="rounded-lg bg-emerald-500/10 border border-emerald-500/30 p-3 text-xs text-emerald-200 space-y-1">
              <p className="font-semibold">Zero paid spend enforced</p>
              <p className="text-emerald-200/80">
                Check provider pricing before use. Fish Audio requests use{' '}
                <code>s2.1-pro-free</code>. Keys are stored in this browser and sent through the local server to each provider.
              </p>
            </div>

            <div className="space-y-3">
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs font-medium text-slate-300">
                    Deepgram API Key (Nova-3 Transcription)
                  </label>
                  <a
                    href="https://console.deepgram.com/"
                    target="_blank"
                    rel="noreferrer"
                    className="text-[11px] text-indigo-400 hover:underline"
                  >
                    Get Deepgram key ↗
                  </a>
                </div>
                <input
                  type="password"
                  value={deepgramKey}
                  onChange={(e) => setDeepgramKey(e.target.value)}
                  placeholder={envHasDg ? 'Using server DEEPGRAM_API_KEY (or override here)' : 'Paste Deepgram key...'}
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white"
                />
                {keyCheckStatus?.deepgram && (
                  <p
                    className={`mt-1 text-[11px] flex items-center gap-1 ${
                      keyCheckStatus.deepgram.valid ? 'text-emerald-400' : 'text-rose-400'
                    }`}
                  >
                    {keyCheckStatus.deepgram.valid ? (
                      <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                    ) : (
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                    )}
                    {keyCheckStatus.deepgram.message}
                  </p>
                )}
              </div>

              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs font-medium text-slate-300">
                    Fish Audio API Key (s2.1-pro-free Voice Cloning & Stock)
                  </label>
                  <a
                    href="https://fish.audio/"
                    target="_blank"
                    rel="noreferrer"
                    className="text-[11px] text-indigo-400 hover:underline"
                  >
                    Get Fish key ↗
                  </a>
                </div>
                <input
                  type="password"
                  value={fishKey}
                  onChange={(e) => setFishKey(e.target.value)}
                  placeholder={envHasFish ? 'Using server FISH_API_KEY (or override here)' : 'Paste Fish Audio key...'}
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white"
                />
                {keyCheckStatus?.fish && (
                  <p
                    className={`mt-1 text-[11px] flex items-center gap-1 ${
                      keyCheckStatus.fish.valid ? 'text-emerald-400' : 'text-rose-400'
                    }`}
                  >
                    {keyCheckStatus.fish.valid ? (
                      <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                    ) : (
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                    )}
                    {keyCheckStatus.fish.message}
                  </p>
                )}
              </div>

              <div className="pt-2 border-t border-slate-800 space-y-2">
                <label className="block text-xs font-medium text-slate-300">
                  Optional Geo-Bypass Proxy (for country-restricted YouTube videos)
                </label>
                <input
                  type="text"
                  value={proxyUrl}
                  onChange={(e) => setProxyUrl(e.target.value)}
                  placeholder="socks5://user:pass@br-proxy.example.com:1080 or http://..."
                  className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white"
                />
                <label className="flex items-center gap-2 text-xs text-slate-400 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={alwaysProxy}
                    onChange={(e) => setAlwaysProxy(e.target.checked)}
                    className="accent-indigo-500"
                  />
                  Always route downloads through proxy (default: direct first, proxy only on geo-block)
                </label>
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 pt-2">
              <button
                onClick={validateKeys}
                disabled={checkingKeys || (!deepgramKey.trim() && !fishKey.trim())}
                className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-xs font-medium text-slate-200 inline-flex items-center gap-1.5 cursor-pointer"
              >
                {checkingKeys ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
                Test Keys
              </button>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setShowSettings(false)}
                  className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-300 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  onClick={saveSettings}
                  className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white cursor-pointer"
                >
                  Save Locally
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default App
