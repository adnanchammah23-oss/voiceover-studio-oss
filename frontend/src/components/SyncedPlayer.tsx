import React, { useEffect, useRef, useState } from 'react'
import { Download, Loader2, Pause, Play, Volume2, VolumeX, Waves } from 'lucide-react'
import type { Project, Speaker, Utterance } from '../types'

interface Props {
  project: Project
  speakers: Speaker[]
  utterances: Utterance[]
  currentTime: number
  seekRequest: { time: number; nonce: number } | null
  onTimeUpdate: (t: number) => void
  onExported: (url: string) => void
}

function fmtTime(sec: number): string {
  const s = Math.max(0, Math.floor(sec))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = s % 60
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
  return `${m}:${String(r).padStart(2, '0')}`
}

export const SyncedPlayer: React.FC<Props> = ({
  project,
  speakers,
  utterances,
  currentTime,
  seekRequest,
  onTimeUpdate,
  onExported,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const origAudioRef = useRef<HTMLAudioElement | null>(null)
  const voAudioRef = useRef<HTMLAudioElement | null>(null)

  const [playing, setPlaying] = useState(false)
  const [duration, setDuration] = useState(project.duration || 0)
  const [voVolume, setVoVolume] = useState(1.0)
  const [origVolume, setOrigVolume] = useState(0.18)
  const [autoDuck, setAutoDuck] = useState(true)
  const [playbackRate, setPlaybackRate] = useState(1.0)
  const [exporting, setExporting] = useState(false)
  const [exportErr, setExportErr] = useState<string | null>(null)

  const speakerById = React.useMemo(() => {
    const m: Record<string, Speaker> = {}
    for (const s of speakers) m[s.id] = s
    return m
  }, [speakers])

  const activeUtterance = React.useMemo(() => {
    if (utterances.length === 0) return null
    let lo = 0
    let hi = utterances.length - 1
    while (lo <= hi) {
      const mid = (lo + hi) >> 1
      const u = utterances[mid]
      if (currentTime >= u.start_time - 0.08 && currentTime <= u.end_time + 0.12) {
        return u
      }
      if (currentTime < u.start_time - 0.08) {
        hi = mid - 1
      } else {
        lo = mid + 1
      }
    }
    return null
  }, [utterances, currentTime])

  const animFrameRef = useRef<number | null>(null)
  const targetOrigVolRef = useRef<number>(origVolume)

  // Apply volumes + smooth auto-ducking fade (120ms attack / 350ms release) ONLY when dub is audible (voVolume > 0.01)
  useEffect(() => {
    if (voAudioRef.current) {
      voAudioRef.current.volume = Math.max(0, Math.min(1, voVolume))
    }
    const dubIsAudible = project.has_voiceover && voVolume > 0.01
    const target = Math.max(
      0,
      Math.min(1, autoDuck && dubIsAudible && activeUtterance ? origVolume * 0.3 : origVolume),
    )
    targetOrigVolRef.current = target

    const el = origAudioRef.current
    if (!el) return
    if (animFrameRef.current) cancelAnimationFrame(animFrameRef.current)

    const startVol = el.volume
    const delta = target - startVol
    if (Math.abs(delta) < 0.002) {
      el.volume = target
      return
    }
    const durationMs = delta < 0 ? 120 : 350
    const startTs = performance.now()

    const step = (now: number) => {
      const progress = Math.min(1, (now - startTs) / durationMs)
      const eased = progress * (2 - progress)
      el.volume = Math.max(0, Math.min(1, startVol + delta * eased))
      if (progress < 1) {
        animFrameRef.current = requestAnimationFrame(step)
      } else {
        el.volume = target
        animFrameRef.current = null
      }
    }
    animFrameRef.current = requestAnimationFrame(step)

    return () => {
      if (animFrameRef.current) cancelAnimationFrame(animFrameRef.current)
    }
  }, [voVolume, origVolume, autoDuck, activeUtterance, project.has_voiceover])

  // Apply playback rate
  useEffect(() => {
    if (videoRef.current) videoRef.current.playbackRate = playbackRate
    if (origAudioRef.current) origAudioRef.current.playbackRate = playbackRate
    if (voAudioRef.current) voAudioRef.current.playbackRate = playbackRate
  }, [playbackRate])

  // Handle external seek requests (uses nonce so clicking the same row twice always seeks)
  useEffect(() => {
    if (!seekRequest) return
    seekTo(seekRequest.time)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seekRequest?.nonce])

  const syncTracksTo = (t: number) => {
    if (origAudioRef.current && Math.abs(origAudioRef.current.currentTime - t) > 0.12) {
      origAudioRef.current.currentTime = t
    }
    if (voAudioRef.current && Math.abs(voAudioRef.current.currentTime - t) > 0.12) {
      voAudioRef.current.currentTime = t
    }
  }

  const seekTo = (t: number) => {
    const clamped = Math.max(0, Math.min(duration || project.duration || 0, t))
    if (videoRef.current) videoRef.current.currentTime = clamped
    if (origAudioRef.current) origAudioRef.current.currentTime = clamped
    if (voAudioRef.current) voAudioRef.current.currentTime = clamped
    onTimeUpdate(clamped)
  }

  const togglePlay = async () => {
    const master = videoRef.current || origAudioRef.current
    if (!master) return
    if (playing) {
      videoRef.current?.pause()
      origAudioRef.current?.pause()
      voAudioRef.current?.pause()
      setPlaying(false)
    } else {
      syncTracksTo(master.currentTime)
      try {
        await videoRef.current?.play()
      } catch {
        // ignore
      }
      try {
        await origAudioRef.current?.play()
      } catch {
        // ignore
      }
      if (project.has_voiceover) {
        try {
          await voAudioRef.current?.play()
        } catch {
          // ignore
        }
      }
      setPlaying(true)
    }
  }

  const handleMasterTimeUpdate = () => {
    const master = videoRef.current || origAudioRef.current
    if (!master) return
    const t = master.currentTime
    onTimeUpdate(t)
    if (playing) {
      syncTracksTo(t)
    }
  }

  const handleEnded = () => {
    setPlaying(false)
    origAudioRef.current?.pause()
    voAudioRef.current?.pause()
  }

  const handleExport = async () => {
    setExporting(true)
    setExportErr(null)
    try {
      const resp = await fetch(`/api/projects/${project.id}/export`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          original_volume: origVolume,
          voiceover_volume: voVolume,
          auto_duck: autoDuck && voVolume > 0.01,
        }),
      })
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: 'Export failed' }))
        throw new Error(err.detail || 'Export failed')
      }
      const data = await resp.json()
      onExported(data.export_url)
      window.open(data.export_url, '_blank')
    } catch (e: unknown) {
      setExportErr(e instanceof Error ? e.message : 'Export failed')
    } finally {
      setExporting(false)
    }
  }

  const activeSpeaker = activeUtterance ? speakerById[activeUtterance.speaker_id] : null

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/80 overflow-hidden min-w-0">
      <div className="relative bg-black aspect-video max-h-[380px] w-full flex items-center justify-center overflow-hidden">
        {project.is_video && project.media_url ? (
          <video
            ref={videoRef}
            src={project.media_url}
            muted
            playsInline
            onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || project.duration)}
            onTimeUpdate={handleMasterTimeUpdate}
            onEnded={handleEnded}
            onClick={togglePlay}
            className="w-full h-full object-contain cursor-pointer"
          />
        ) : (
          <div
            onClick={togglePlay}
            className="w-full h-full flex flex-col items-center justify-center gap-3 cursor-pointer bg-gradient-to-br from-slate-900 to-indigo-950/60"
          >
            <Waves className="w-12 h-12 text-indigo-400" />
            <p className="text-sm text-slate-300 font-medium">{project.title}</p>
          </div>
        )}

        {project.original_audio_url && (
          <audio
            ref={origAudioRef}
            src={project.original_audio_url}
            onLoadedMetadata={(e) => {
              if (!project.is_video) setDuration(e.currentTarget.duration || project.duration)
            }}
            onTimeUpdate={!project.is_video ? handleMasterTimeUpdate : undefined}
            onEnded={!project.is_video ? handleEnded : undefined}
          />
        )}
        {project.has_voiceover && project.voiceover_url && (
          <audio ref={voAudioRef} src={`${project.voiceover_url}?v=${project.updated_at}`} />
        )}

        {activeUtterance && (
          <div className="absolute bottom-2 left-2 right-2 pointer-events-none flex justify-center">
            <div className="max-w-2xl w-full sm:w-auto bg-slate-950/90 backdrop-blur-md border border-slate-700/70 rounded-lg px-3 py-1.5 sm:px-4 sm:py-2 text-center shadow-xl">
              {activeSpeaker && (
                <div className="flex items-center justify-center gap-1.5 mb-0.5 flex-wrap">
                  <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: activeSpeaker.color }} />
                  <span className="text-[10px] sm:text-[11px] font-semibold uppercase tracking-wide text-slate-300">
                    {activeSpeaker.label}
                  </span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                    {project.is_demo === 1
                      ? `Demo TTS (${activeSpeaker.voice_mode === 'clone' ? 'Clone Preset' : 'Stock Preset'})`
                      : activeSpeaker.voice_mode === 'clone'
                      ? 'Cloned Voice'
                      : 'Stock Voice'}
                  </span>
                  {activeUtterance.tts_status !== 'done' && (
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">
                      Pending rebuild
                    </span>
                  )}
                </div>
              )}
              <p className="text-xs sm:text-sm md:text-base font-medium text-white leading-snug line-clamp-2">
                {activeUtterance.translated_text || activeUtterance.source_text}
              </p>
              {activeUtterance.translated_text && (
                <p className="text-[11px] sm:text-xs text-slate-400 mt-0.5 italic line-clamp-1">
                  {activeUtterance.source_text}
                </p>
              )}
            </div>
          </div>
        )}
      </div>

      <div className="p-3 sm:p-4 space-y-3 border-t border-slate-800">
        <div className="flex items-center gap-2 sm:gap-3 flex-wrap sm:flex-nowrap min-w-0">
          <button
            onClick={togglePlay}
            className="w-9 h-9 rounded-full bg-indigo-600 hover:bg-indigo-500 flex items-center justify-center text-white transition cursor-pointer shrink-0"
            title={playing ? 'Pause' : 'Play'}
          >
            {playing ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4 ml-0.5" />}
          </button>

          <span className="text-xs font-mono text-slate-400 shrink-0 tabular-nums">{fmtTime(currentTime)}</span>
          <input
            type="range"
            min={0}
            max={duration || project.duration || 1}
            step={0.1}
            value={currentTime}
            onChange={(e) => seekTo(parseFloat(e.target.value))}
            className="flex-1 accent-indigo-500 cursor-pointer min-w-[100px]"
          />
          <span className="text-xs font-mono text-slate-400 shrink-0 tabular-nums">
            {fmtTime(duration || project.duration)}
          </span>

          <select
            value={playbackRate}
            onChange={(e) => setPlaybackRate(parseFloat(e.target.value))}
            className="bg-slate-800 border border-slate-700 rounded-md px-2 py-1 text-xs text-slate-200 shrink-0"
          >
            <option value={0.75}>0.75x</option>
            <option value={1}>1.0x</option>
            <option value={1.25}>1.25x</option>
            <option value={1.5}>1.5x</option>
          </select>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-1">
          <div className="bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2 flex items-center gap-2.5 min-w-0">
            {voVolume <= 0.01 ? (
              <VolumeX className="w-4 h-4 text-slate-500 shrink-0" />
            ) : (
              <Volume2 className="w-4 h-4 text-indigo-400 shrink-0" />
            )}
            <div className="flex-1 min-w-0">
              <div className="flex justify-between text-[11px] text-slate-300 mb-1">
                <span>English Voiceover</span>
                <span className="font-mono">{Math.round(voVolume * 100)}%</span>
              </div>
              <input
                type="range"
                min={0}
                max={1}
                step={0.02}
                value={voVolume}
                onChange={(e) => setVoVolume(parseFloat(e.target.value))}
                disabled={!project.has_voiceover}
                className="w-full accent-indigo-500 cursor-pointer disabled:opacity-40"
              />
            </div>
          </div>

          <div className="bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2 flex items-center gap-2.5 min-w-0">
            {origVolume <= 0.01 ? (
              <VolumeX className="w-4 h-4 text-slate-500 shrink-0" />
            ) : (
              <Volume2 className="w-4 h-4 text-emerald-400 shrink-0" />
            )}
            <div className="flex-1 min-w-0">
              <div className="flex justify-between text-[11px] text-slate-300 mb-1">
                <span>Original Video Audio</span>
                <span className="font-mono">{Math.round(origVolume * 100)}%</span>
              </div>
              <input
                type="range"
                min={0}
                max={1}
                step={0.02}
                value={origVolume}
                onChange={(e) => setOrigVolume(parseFloat(e.target.value))}
                className="w-full accent-emerald-500 cursor-pointer"
              />
            </div>
          </div>

          <div className="bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2 flex items-center justify-between gap-2 min-w-0">
            <label className="flex items-center gap-2 text-xs text-slate-200 cursor-pointer select-none min-w-0">
              <input
                type="checkbox"
                checked={autoDuck}
                onChange={(e) => setAutoDuck(e.target.checked)}
                className="rounded accent-indigo-500 shrink-0"
              />
              <span className="truncate">Auto-Duck</span>
            </label>

            <button
              onClick={handleExport}
              disabled={!project.has_voiceover || project.mix_outdated || exporting}
              title={
                project.mix_outdated
                  ? 'Click Update Changed Voices first so export includes your latest changes'
                  : 'Export dubbed file'
              }
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-xs font-medium text-white transition cursor-pointer shrink-0"
            >
              {exporting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
              Export {project.is_video ? 'MP4' : 'MP3'}
            </button>
          </div>
        </div>

        {exporting && (
          <div className="flex items-center gap-2 text-xs text-indigo-300 bg-indigo-950/40 border border-indigo-500/30 rounded-lg px-3 py-2">
            <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            <span>Mixing & encoding dubbed {project.is_video ? 'MP4' : 'MP3'} (audio/video only, no burned-in captions)...</span>
          </div>
        )}
        {exportErr && <p className="text-xs text-rose-400">{exportErr}</p>}
      </div>
    </div>
  )
}
