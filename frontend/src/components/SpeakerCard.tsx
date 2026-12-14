import React, { useEffect, useRef, useState } from 'react'
import { Bookmark, Check, GitMerge, Link2, Loader2, Mic, Play, Search, Square, UserCheck, Volume2 } from 'lucide-react'
import type { DefaultVoice, SavedVoice, Speaker, StockVoice } from '../types'

interface Props {
  speaker: Speaker
  allSpeakers: Speaker[]
  curatedVoices: StockVoice[]
  savedVoices: SavedVoice[]
  defaultVoice?: DefaultVoice
  fishApiKey: string
  onUpdate: (speakerId: string, patch: Partial<Speaker>) => Promise<void>
  onMerge: (sourceId: string, targetId: string) => Promise<void>
  onSaveDefault: (slotIndex: number, voiceId: string, voiceName: string) => Promise<void>
  onSavePreset: (speakerId: string, name: string, setDefaultSlot: number | null) => Promise<void>
}

export const SpeakerCard: React.FC<Props> = ({
  speaker,
  allSpeakers,
  curatedVoices,
  savedVoices,
  defaultVoice,
  fishApiKey,
  onUpdate,
  onMerge,
  onSaveDefault,
  onSavePreset,
}) => {
  const [label, setLabel] = useState(speaker.label)
  const [playingRef, setPlayingRef] = useState(false)
  const [previewingId, setPreviewingId] = useState<string | null>(null)
  const [loadingPreviewId, setLoadingPreviewId] = useState<string | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [showSearch, setShowSearch] = useState(false)
  const [searchQuery, setSearchQuery] = useState('podcast')
  const [searchResults, setSearchResults] = useState<StockVoice[]>([])
  const [searching, setSearching] = useState(false)
  const [pasteInput, setPasteInput] = useState('')
  const [lookingUp, setLookingUp] = useState(false)
  const [lookupError, setLookupError] = useState<string | null>(null)
  const [savingDefault, setSavingDefault] = useState(false)
  const [savingPreset, setSavingPreset] = useState(false)
  const [presetSavedNotice, setPresetSavedNotice] = useState(false)
  const [pendingMergeTarget, setPendingMergeTarget] = useState('')

  const refAudioEl = useRef<HTMLAudioElement | null>(null)
  const previewAudioEl = useRef<HTMLAudioElement | null>(null)

  useEffect(() => {
    setLabel(speaker.label)
  }, [speaker.label])

  const stopPreview = () => {
    if (previewAudioEl.current) {
      previewAudioEl.current.pause()
      previewAudioEl.current.currentTime = 0
    }
    setPreviewingId(null)
    setLoadingPreviewId(null)
  }

  const playVoicePreview = async (voiceId: string, directSampleUrl?: string | null) => {
    setPreviewError(null)
    if (previewingId === voiceId) {
      stopPreview()
      return
    }
    stopPreview()
    setLoadingPreviewId(voiceId)
    try {
      const src =
        directSampleUrl ||
        `/api/voices/preview?${new URLSearchParams({
          voice_id: voiceId,
          fish_api_key: fishApiKey,
        }).toString()}`
      const audio = new Audio(src)
      previewAudioEl.current = audio
      audio.onended = () => setPreviewingId(null)
      audio.onerror = () => {
        setLoadingPreviewId(null)
        setPreviewingId(null)
        setPreviewError('Preview unavailable (add Fish API key for live previews).')
      }
      await audio.play()
      setLoadingPreviewId(null)
      setPreviewingId(voiceId)
    } catch {
      setLoadingPreviewId(null)
      setPreviewingId(null)
      setPreviewError('Preview unavailable (add Fish API key for live previews).')
    }
  }

  const toggleSample = () => {
    if (!refAudioEl.current) return
    if (playingRef) {
      refAudioEl.current.pause()
      refAudioEl.current.currentTime = 0
      setPlayingRef(false)
    } else {
      refAudioEl.current.play().catch(() => {})
      setPlayingRef(true)
    }
  }

  const runFishSearch = async () => {
    setSearching(true)
    setLookupError(null)
    try {
      const params = new URLSearchParams({ q: searchQuery, language: 'en', fish_api_key: fishApiKey })
      const resp = await fetch(`/api/voices/fish-search?${params.toString()}`)
      if (resp.ok) {
        const data = await resp.json()
        setSearchResults(data.voices || [])
      } else {
        const data = await resp.json().catch(() => ({}))
        setLookupError(data.detail || 'Could not search Fish Audio library.')
      }
    } finally {
      setSearching(false)
    }
  }

  const handlePasteLookup = async () => {
    if (!pasteInput.trim()) return
    setLookingUp(true)
    setLookupError(null)
    try {
      const params = new URLSearchParams({ input: pasteInput.trim(), fish_api_key: fishApiKey })
      const resp = await fetch(`/api/voices/fish-lookup?${params.toString()}`)
      const data = await resp.json().catch(() => ({}))
      if (!resp.ok) {
        setLookupError(data.detail || 'Could not find that Fish Audio voice.')
        return
      }
      const v: StockVoice = data.voice
      await onUpdate(speaker.id, {
        voice_mode: 'stock',
        stock_voice_id: v.id,
        stock_voice_name: v.name,
      })
      setSearchResults((prev) => [v, ...prev.filter((x) => x.id !== v.id)])
      setPasteInput('')
    } finally {
      setLookingUp(false)
    }
  }

  const otherSpeakers = allSpeakers.filter((s) => s.id !== speaker.id)
  const turnLabel = speaker.utterance_count === 1 ? 'turn' : 'turns'
  const durationDisplay = Number(speaker.speaking_seconds || 0).toFixed(1)
  const refDurDisplay = Number(speaker.ref_duration || 0).toFixed(1)
  const mergeTargetObj = otherSpeakers.find((o) => o.id === pendingMergeTarget)
  const currentVoiceId = speaker.stock_voice_id || curatedVoices[0]?.id || 'default'
  const currentVoiceName =
    speaker.stock_voice_name ||
    savedVoices.find((v) => v.id === currentVoiceId)?.name ||
    curatedVoices.find((v) => v.id === currentVoiceId)?.name ||
    currentVoiceId
  const isSavedDefault =
    speaker.voice_mode === 'stock' && defaultVoice && defaultVoice.voice_id === currentVoiceId

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5 space-y-3 min-w-0 overflow-hidden">
      <div className="flex items-center justify-between gap-2 min-w-0">
        <div className="flex items-center gap-2 flex-1 min-w-0">
          <span className="w-3 h-3 rounded-full shrink-0" style={{ backgroundColor: speaker.color }} />
          <input
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            onBlur={() => {
              if (label.trim() && label.trim() !== speaker.label) {
                onUpdate(speaker.id, { label: label.trim() })
              }
            }}
            className="bg-transparent border-b border-transparent focus:border-indigo-500 outline-none text-sm font-semibold text-white truncate flex-1 min-w-0"
          />
        </div>
        <span className="text-[11px] text-slate-400 shrink-0 tabular-nums">
          {speaker.utterance_count} {turnLabel} · {durationDisplay}s
        </span>
      </div>

      {/* Original Speaker Sample (identify who this speaker is) */}
      {speaker.ref_audio_url && (
        <div className="flex items-center justify-between gap-2 bg-slate-950/70 border border-slate-800/80 rounded-lg px-2.5 py-1.5 min-w-0">
          <button
            onClick={toggleSample}
            className="inline-flex items-center gap-1.5 text-xs text-indigo-300 hover:text-indigo-200 cursor-pointer truncate min-w-0"
          >
            {playingRef ? (
              <Square className="w-3 h-3 fill-current shrink-0" />
            ) : (
              <Play className="w-3 h-3 fill-current shrink-0" />
            )}
            <span className="truncate">Original Clip ({refDurDisplay}s)</span>
          </button>
          <span className="text-[10px] text-slate-500 shrink-0">Source voice</span>
          <audio ref={refAudioEl} src={speaker.ref_audio_url} onEnded={() => setPlayingRef(false)} />
        </div>
      )}

      {/* Voice Mode Selector: Fish Library first, 1-Click Clone optional */}
      <div className="grid grid-cols-2 gap-1.5">
        <button
          onClick={() => onUpdate(speaker.id, { voice_mode: 'stock' })}
          className={`flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium border transition cursor-pointer min-w-0 ${
            speaker.voice_mode === 'stock'
              ? 'bg-emerald-600/20 border-emerald-500 text-emerald-200'
              : 'bg-slate-950/50 border-slate-800 text-slate-400 hover:text-slate-200'
          }`}
        >
          <Volume2 className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">Fish Library</span>
        </button>
        <button
          onClick={() => onUpdate(speaker.id, { voice_mode: 'clone' })}
          className={`flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium border transition cursor-pointer min-w-0 ${
            speaker.voice_mode === 'clone'
              ? 'bg-indigo-600/20 border-indigo-500 text-indigo-200'
              : 'bg-slate-950/50 border-slate-800 text-slate-400 hover:text-slate-200'
          }`}
        >
          <UserCheck className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">1-Click Clone</span>
        </button>
      </div>

      {/* Fish Audio Library Picker with Preview + Save Default + Paste URL/ID */}
      {speaker.voice_mode === 'stock' ? (
        <div className="space-y-2 min-w-0">
          <div className="flex items-center gap-1 min-w-0 w-full">
            <select
              value={currentVoiceId}
              onChange={(e) => {
                const val = e.target.value
                const chosen =
                  savedVoices.find((v) => v.id === val) ||
                  curatedVoices.find((v) => v.id === val) ||
                  searchResults.find((v) => v.id === val)
                onUpdate(speaker.id, {
                  voice_mode: 'stock',
                  stock_voice_id: val,
                  stock_voice_name: chosen?.name || val,
                })
              }}
              className="flex-1 min-w-0 w-full max-w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-200 truncate"
            >
              {savedVoices.length > 0 && (
                <optgroup label="Saved Voices">
                  {savedVoices.map((v) => (
                    <option key={v.id} value={v.id}>
                      ★ {v.name}
                    </option>
                  ))}
                </optgroup>
              )}
              <optgroup label="Curated Voices">
                {curatedVoices.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.name}
                  </option>
                ))}
              </optgroup>
              {currentVoiceId &&
                !curatedVoices.some((v) => v.id === currentVoiceId) &&
                !savedVoices.some((v) => v.id === currentVoiceId) && (
                  <optgroup label="Selected Fish Voice">
                    <option value={currentVoiceId}>{currentVoiceName}</option>
                  </optgroup>
                )}
            </select>

            <button
              onClick={() => playVoicePreview(currentVoiceId)}
              disabled={loadingPreviewId === currentVoiceId}
              className={`px-2 py-1.5 rounded-lg text-xs inline-flex items-center justify-center cursor-pointer shrink-0 transition ${
                previewingId === currentVoiceId
                  ? 'bg-emerald-600 text-white'
                  : 'bg-slate-800 hover:bg-slate-700 text-emerald-300'
              }`}
              title="Preview this Fish voice"
              aria-label="Preview selected voice"
            >
              {loadingPreviewId === currentVoiceId ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : previewingId === currentVoiceId ? (
                <Square className="w-3.5 h-3.5 fill-current" />
              ) : (
                <Play className="w-3.5 h-3.5 fill-current" />
              )}
            </button>

            <button
              onClick={async () => {
                setSavingDefault(true)
                try {
                  await onSaveDefault(speaker.speaker_index, currentVoiceId, currentVoiceName)
                } finally {
                  setSavingDefault(false)
                }
              }}
              disabled={savingDefault}
              className={`px-2 py-1.5 rounded-lg text-xs inline-flex items-center justify-center cursor-pointer shrink-0 transition ${
                isSavedDefault
                  ? 'bg-amber-500/20 border border-amber-500/40 text-amber-300'
                  : 'bg-slate-800 hover:bg-slate-700 text-slate-300'
              }`}
              title={
                isSavedDefault
                  ? `Saved as default for Speaker ${speaker.speaker_index + 1}`
                  : `Save as default for Speaker ${speaker.speaker_index + 1}`
              }
              aria-label="Save as default voice"
            >
              {isSavedDefault ? <Check className="w-3.5 h-3.5" /> : <Bookmark className="w-3.5 h-3.5" />}
            </button>

            <button
              onClick={() => {
                const next = !showSearch
                setShowSearch(next)
                if (next && searchResults.length === 0) {
                  runFishSearch()
                }
              }}
              className={`px-2 py-1.5 rounded-lg text-xs inline-flex items-center justify-center cursor-pointer shrink-0 transition ${
                showSearch ? 'bg-indigo-600 text-white' : 'bg-slate-800 hover:bg-slate-700 text-slate-200'
              }`}
              title="Browse Fish Audio library or paste a voice URL"
              aria-label="Browse Fish Audio voices"
            >
              <Search className="w-3.5 h-3.5" />
            </button>
          </div>

          {isSavedDefault && (
            <p className="text-[10px] text-amber-300/90">
              Default voice saved for Speaker {speaker.speaker_index + 1} on future videos.
            </p>
          )}
          {previewError && <p className="text-[11px] text-amber-300">{previewError}</p>}

          {showSearch && (
            <div className="bg-slate-950 border border-slate-800 rounded-lg p-2.5 space-y-2 min-w-0">
              <div className="flex gap-1.5 min-w-0">
                <input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      runFishSearch()
                    }
                  }}
                  placeholder="Search Fish voices (podcast, narrator, deep)..."
                  className="flex-1 min-w-0 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-white"
                />
                <button
                  onClick={runFishSearch}
                  disabled={searching}
                  className="px-2.5 py-1 rounded bg-indigo-600 hover:bg-indigo-500 text-xs text-white cursor-pointer shrink-0"
                >
                  {searching ? '...' : 'Search'}
                </button>
              </div>

              <div className="flex gap-1.5 min-w-0">
                <div className="relative flex-1 min-w-0">
                  <Link2 className="w-3 h-3 text-slate-500 absolute left-2 top-1/2 -translate-y-1/2" />
                  <input
                    value={pasteInput}
                    onChange={(e) => setPasteInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault()
                        handlePasteLookup()
                      }
                    }}
                    placeholder="Or paste fish.audio/m/... URL or ID"
                    className="w-full bg-slate-900 border border-slate-700 rounded pl-6 pr-2 py-1 text-xs text-white"
                  />
                </div>
                <button
                  onClick={handlePasteLookup}
                  disabled={lookingUp || !pasteInput.trim()}
                  className="px-2.5 py-1 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-xs text-white cursor-pointer shrink-0"
                >
                  {lookingUp ? '...' : 'Use ID'}
                </button>
              </div>

              {lookupError && <p className="text-[11px] text-rose-300">{lookupError}</p>}

              <div className="max-h-40 overflow-y-auto space-y-1">
                {searchResults.map((v) => (
                  <div
                    key={v.id}
                    className="px-2 py-1.5 rounded bg-slate-900/70 hover:bg-slate-800/90 text-xs text-slate-200 flex items-center justify-between gap-1.5 min-w-0"
                  >
                    <button
                      onClick={() => playVoicePreview(v.id, v.sample_url)}
                      className={`p-1 rounded cursor-pointer shrink-0 ${
                        previewingId === v.id
                          ? 'bg-emerald-600 text-white'
                          : 'bg-slate-800 hover:bg-slate-700 text-emerald-300'
                      }`}
                      title="Play sample preview"
                      aria-label={`Preview ${v.name}`}
                    >
                      {loadingPreviewId === v.id ? (
                        <Loader2 className="w-3 h-3 animate-spin" />
                      ) : previewingId === v.id ? (
                        <Square className="w-3 h-3 fill-current" />
                      ) : (
                        <Play className="w-3 h-3 fill-current" />
                      )}
                    </button>
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium text-slate-100">{v.name}</p>
                      {v.author && <p className="truncate text-[10px] text-slate-500">by {v.author}</p>}
                    </div>
                    <button
                      onClick={() => {
                        onUpdate(speaker.id, {
                          voice_mode: 'stock',
                          stock_voice_id: v.id,
                          stock_voice_name: v.name,
                        })
                        setShowSearch(false)
                      }}
                      className="px-2 py-0.5 rounded bg-indigo-600/30 hover:bg-indigo-600 text-[11px] text-indigo-200 hover:text-white cursor-pointer shrink-0"
                    >
                      Pick
                    </button>
                  </div>
                ))}
                {searchResults.length === 0 && !searching && (
                  <p className="text-[11px] text-slate-500">
                    Search Fish Audio voices or paste any fish.audio/m/... link.
                  </p>
                )}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-2">
          <p className="text-[11px] text-slate-400 flex items-start gap-1.5 leading-snug">
            <Mic className="w-3 h-3 text-indigo-400 shrink-0 mt-0.5" />
            <span>
              Zero-shot Fish clone from this speaker&apos;s cleanest clip ({refDurDisplay}s) — no tuning needed.
            </span>
          </p>
          {speaker.ref_audio_url && (
            <button
              onClick={async () => {
                setSavingPreset(true)
                try {
                  await onSavePreset(speaker.id, `${speaker.label} (Saved Voice)`, speaker.speaker_index)
                  setPresetSavedNotice(true)
                  setTimeout(() => setPresetSavedNotice(false), 3000)
                } finally {
                  setSavingPreset(false)
                }
              }}
              disabled={savingPreset}
              className="w-full px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-amber-200 inline-flex items-center justify-center gap-1.5 cursor-pointer transition"
            >
              {presetSavedNotice ? (
                <>
                  <Check className="w-3.5 h-3.5 text-emerald-400" />
                  Saved to Voices &amp; Default Slot {speaker.speaker_index + 1}
                </>
              ) : (
                <>
                  <Bookmark className="w-3.5 h-3.5" />
                  {savingPreset ? 'Saving...' : 'Save This Voice as Default Preset'}
                </>
              )}
            </button>
          )}
        </div>
      )}

      {/* Safe Merge Speaker */}
      {otherSpeakers.length > 0 && (
        <div className="pt-1.5 border-t border-slate-800/70 space-y-1.5 min-w-0">
          <div className="flex items-center gap-1.5 min-w-0">
            <GitMerge className="w-3 h-3 text-slate-500 shrink-0" />
            <select
              value={pendingMergeTarget}
              onChange={(e) => setPendingMergeTarget(e.target.value)}
              className="flex-1 min-w-0 bg-transparent text-[11px] text-slate-400 hover:text-slate-200 outline-none cursor-pointer truncate"
            >
              <option value="">Merge duplicate speaker into...</option>
              {otherSpeakers.map((o) => (
                <option key={o.id} value={o.id} className="bg-slate-900">
                  {o.label}
                </option>
              ))}
            </select>
          </div>
          {mergeTargetObj && (
            <div className="flex items-center justify-between gap-2 bg-amber-500/10 border border-amber-500/30 rounded-lg px-2.5 py-1.5">
              <span className="text-[11px] text-amber-200 truncate">
                Merge into <strong>{mergeTargetObj.label}</strong>?
              </span>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  onClick={async () => {
                    const target = pendingMergeTarget
                    setPendingMergeTarget('')
                    await onMerge(speaker.id, target)
                  }}
                  className="px-2 py-0.5 rounded bg-amber-500 hover:bg-amber-400 text-slate-950 text-[11px] font-semibold cursor-pointer"
                >
                  Confirm
                </button>
                <button
                  onClick={() => setPendingMergeTarget('')}
                  className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] cursor-pointer"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
