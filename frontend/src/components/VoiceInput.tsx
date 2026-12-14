import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { Mic, Square } from 'lucide-react'
import { VoiceBeam, useMicrophone } from 'voice-glow'
import { VoiceRing } from 'voice-ring'
import type * as SpeechSDK from 'microsoft-cognitiveservices-speech-sdk'

import { getSpeechToken, type ApiFailure } from '../api/client'

const MAX_RECORDING_MS = 5 * 60 * 1000
const CONNECT_TIMEOUT_MS = 15 * 1000
const STOP_GRACE_MS = 2500

type Phase = 'idle' | 'starting' | 'listening' | 'stopping'
type Language = 'zh-TW' | 'en-US'

interface SpeechResources {
  recognizer: SpeechSDK.SpeechRecognizer
  audio: SpeechSDK.AudioConfig
  config: SpeechSDK.SpeechConfig
}

function tokenErrorMessage(error: ApiFailure): string {
  if (error.kind === 'http') {
    switch (error.status) {
      case 404:
        return '工作階段已失效，請重新整理網頁後再試。'
      case 429:
        return '語音啟動太頻繁，請稍後再試；仍可直接輸入文字。'
      case 503:
        return 'Azure Speech 尚未設定，請先在後端設定金鑰與區域；仍可直接輸入文字。'
      default:
        return 'Azure Speech 權杖暫時無法取得，請稍後再試或直接輸入文字。'
    }
  }
  return '無法連接語音服務，請檢查後端連線或直接輸入文字。'
}

function joinSpeech(chunks: string[], language: Language): string {
  return chunks.filter(Boolean).join(language === 'zh-TW' ? '' : ' ').trim()
}

export function VoiceInput({ id, sessionId, name, value, onChange, maxLength, placeholder, required, disabled, onKeyDown }: {
  id: string
  sessionId: string | null
  name?: string
  value: string
  onChange: (value: string) => void
  maxLength?: number
  placeholder?: string
  required?: boolean
  disabled?: boolean
  onKeyDown?: (event: KeyboardEvent<HTMLTextAreaElement>) => void
}) {
  const mic = useMicrophone()
  const [language, setLanguage] = useState<Language>('zh-TW')
  const [phase, setPhase] = useState<Phase>('idle')
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)

  const mounted = useRef(true)
  const run = useRef(0)
  const phaseRef = useRef<Phase>('idle')
  const resources = useRef<SpeechResources | null>(null)
  const recordingTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const stopTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const tokenController = useRef<AbortController | null>(null)
  const pendingMicStart = useRef<Promise<MediaStream | null> | null>(null)
  const baseText = useRef('')
  const finalChunks = useRef<string[]>([])
  const interim = useRef('')
  const currentLanguage = useRef<Language>('zh-TW')
  const change = useRef(onChange)
  const stopMicrophone = useRef(mic.stop)
  const textFieldRef = useRef<HTMLTextAreaElement | null>(null)
  const previousInput = useRef({ value, sessionId, id })
  change.current = onChange
  stopMicrophone.current = mic.stop

  function isCurrent(id: number): boolean {
    return mounted.current && run.current === id
  }

  function isIdle(): boolean {
    return phaseRef.current === 'idle'
  }

  function clearTimers() {
    if (recordingTimer.current) clearTimeout(recordingTimer.current)
    if (stopTimer.current) clearTimeout(stopTimer.current)
    recordingTimer.current = null
    stopTimer.current = null
  }

  function releaseResources() {
    tokenController.current?.abort()
    tokenController.current = null
    const current = resources.current
    resources.current = null
    if (current) {
      try { current.recognizer.close() } catch { /* Continue releasing the microphone. */ }
      try { current.audio.close() } catch { /* Continue releasing the microphone. */ }
      try { current.config.close() } catch { /* Continue releasing the microphone. */ }
    }
    stopMicrophone.current()
  }

  function complete(id: number, commit: boolean) {
    if (!isCurrent(id)) return
    run.current += 1
    phaseRef.current = 'idle'
    clearTimers()
    releaseResources()
    setPhase('idle')
    setOpen(false)
    if (commit) {
      const transcript = joinSpeech([...finalChunks.current, interim.current], currentLanguage.current)
      if (transcript) {
        const combined = [baseText.current.trim(), transcript].filter(Boolean).join(' ')
        change.current(maxLength === undefined ? combined : combined.slice(0, maxLength))
      }
    }
  }

  useEffect(() => {
    mounted.current = true
    const form = textFieldRef.current?.form
    const blockActiveSubmission = (event: Event) => {
      if (phaseRef.current === 'idle') return
      event.preventDefault()
      event.stopImmediatePropagation()
    }
    form?.addEventListener('submit', blockActiveSubmission, true)
    return () => {
      mounted.current = false
      run.current += 1
      phaseRef.current = 'idle'
      clearTimers()
      releaseResources()
      form?.removeEventListener('submit', blockActiveSubmission, true)
    }
  }, []) // Resource refs and the microphone stop function remain current across renders.

  useEffect(() => {
    const previous = previousInput.current
    previousInput.current = { value, sessionId, id }
    if (phaseRef.current !== 'idle' &&
      (disabled || previous.value !== value || previous.sessionId !== sessionId || previous.id !== id)) {
      complete(run.current, false)
    }
  }, [value, sessionId, id, disabled])

  function stopRecording() {
    if (phaseRef.current !== 'listening') return
    const id = run.current
    const recognizer = resources.current?.recognizer
    phaseRef.current = 'stopping'
    setPhase('stopping')
    if (recordingTimer.current) clearTimeout(recordingTimer.current)
    recordingTimer.current = null
    if (!recognizer) {
      complete(id, true)
      return
    }

    let finished = false
    const finish = () => {
      if (finished) return
      finished = true
      complete(id, true)
    }
    stopTimer.current = setTimeout(finish, STOP_GRACE_MS)
    try {
      recognizer.stopContinuousRecognitionAsync(finish, () => {
        if (isCurrent(id)) setError('Azure Speech 停止辨識時發生錯誤；已保留目前文字。')
        finish()
      })
    } catch {
      setError('Azure Speech 停止辨識時發生錯誤；已保留目前文字。')
      finish()
    }
  }

  async function start() {
    if (phaseRef.current !== 'idle' || disabled) return
    if (!sessionId) {
      setError('工作階段尚未建立，請重新整理網頁或直接輸入文字。')
      return
    }
    if (!mic.supported) {
      setError('此瀏覽器不支援麥克風擷取，請直接輸入文字。')
      return
    }

    const id = ++run.current
    phaseRef.current = 'starting'
    setPhase('starting')
    setOpen(true)
    setError(null)
    baseText.current = value
    finalChunks.current = []
    interim.current = ''
    currentLanguage.current = language
    setDraft('')
    recordingTimer.current = setTimeout(() => {
      if (!isCurrent(id) || phaseRef.current !== 'starting') return
      setError('Azure Speech 連線逾時，請檢查網路後重試或直接輸入文字。')
      complete(id, false)
    }, CONNECT_TIMEOUT_MS)

    const controller = new AbortController()
    tokenController.current = controller
    const tokenResult = await getSpeechToken(sessionId, controller.signal)
    if (!isCurrent(id)) return
    if (!tokenResult.ok) {
      setError(tokenErrorMessage(tokenResult.error))
      complete(id, false)
      return
    }
    const { token, region } = tokenResult.data
    if (!token || !region) {
      setError('Azure Speech 權杖回應不完整，請稍後再試或直接輸入文字。')
      complete(id, false)
      return
    }

    let sdk: typeof SpeechSDK
    try {
      sdk = await import('microsoft-cognitiveservices-speech-sdk')
    } catch {
      if (isCurrent(id)) {
        setError('無法載入 Azure Speech 元件，請重新整理網頁或直接輸入文字。')
        complete(id, false)
      }
      return
    }
    if (!isCurrent(id)) return

    let stream: MediaStream | null
    try {
      const olderCapture = pendingMicStart.current
      if (olderCapture) {
        try { await olderCapture } catch { /* Retry with a fresh permission request. */ }
        if (!isCurrent(id)) return
        stopMicrophone.current()
      }
      const capture = mic.start()
      pendingMicStart.current = capture
      try {
        stream = await capture
      } finally {
        if (pendingMicStart.current === capture) pendingMicStart.current = null
      }
    } catch {
      if (isCurrent(id)) {
        setError('無法取得麥克風權限，請檢查瀏覽器設定或直接輸入文字。')
        complete(id, false)
      }
      return
    }
    if (!isCurrent(id)) {
      stream?.getTracks().forEach((track) => track.stop())
      if (isIdle()) stopMicrophone.current()
      return
    }
    if (!stream) {
      setError('無法取得麥克風權限，請檢查瀏覽器設定或直接輸入文字。')
      complete(id, false)
      return
    }

    try {
      const config = sdk.SpeechConfig.fromAuthorizationToken(token, region)
      config.speechRecognitionLanguage = language
      const audio = sdk.AudioConfig.fromStreamInput(stream)
      const recognizer = new sdk.SpeechRecognizer(config, audio)
      resources.current = { recognizer, audio, config }

      recognizer.recognizing = (_, event) => {
        if (!isCurrent(id)) return
        interim.current = event.result.text.trim()
        setDraft(joinSpeech([...finalChunks.current, interim.current], language))
      }
      recognizer.recognized = (_, event) => {
        if (!isCurrent(id)) return
        if (event.result.reason === sdk.ResultReason.RecognizedSpeech && event.result.text.trim()) {
          finalChunks.current.push(event.result.text.trim())
        }
        interim.current = ''
        setDraft(joinSpeech(finalChunks.current, language))
      }
      recognizer.canceled = (_, event) => {
        if (!isCurrent(id) || phaseRef.current === 'stopping') return
        if (event.reason === sdk.CancellationReason.Error) {
          setError('Azure Speech 辨識中斷，請檢查服務連線後重試；已保留目前文字。')
        }
        complete(id, true)
      }
      recognizer.sessionStopped = () => complete(id, true)
      recognizer.startContinuousRecognitionAsync(
        () => {
          if (!isCurrent(id)) return
          if (recordingTimer.current) clearTimeout(recordingTimer.current)
          phaseRef.current = 'listening'
          setPhase('listening')
          recordingTimer.current = setTimeout(stopRecording, MAX_RECORDING_MS)
        },
        () => {
          if (!isCurrent(id)) return
          setError('Azure Speech 無法開始辨識，請檢查服務連線或直接輸入文字。')
          complete(id, true)
        },
      )
    } catch {
      if (isCurrent(id)) {
        setError('Azure Speech 無法啟動，請稍後再試或直接輸入文字。')
        complete(id, true)
      }
    }
  }

  const textField = <textarea ref={textFieldRef} id={id} name={name} value={value} maxLength={maxLength} placeholder={placeholder}
    required={required} disabled={disabled || phase !== 'idle'} onChange={(event) => onChange(event.currentTarget.value)}
    onKeyDown={onKeyDown} />

  return <div className="voice-input">
    {typeof window.matchMedia === 'function'
      ? <VoiceBeam stream={mic.stream} active={mic.state === 'live'} theme="auto" type="default">{textField}</VoiceBeam>
      : textField}
    <div className="voice-input-controls">
      <label htmlFor={`${id}-voice-language`}>語音語言</label>
      <select id={`${id}-voice-language`} value={language} disabled={phase !== 'idle' || disabled}
        onChange={(event) => setLanguage(event.currentTarget.value as Language)}>
        <option value="zh-TW">繁體中文</option><option value="en-US">English</option>
      </select>
      <button type="button" className="secondary-button" disabled={disabled || phase !== 'idle'}
        onClick={() => void start()} aria-label="開始語音輸入"><Mic size={17} aria-hidden="true" /> {phase === 'starting' ? '正在連線…' : '語音輸入'}</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {open && <div className="voice-dialog-backdrop"><div role="dialog" aria-modal="true" aria-label="語音輸入" className="voice-dialog">
      <h3>{phase === 'starting' ? '正在連線' : phase === 'stopping' ? '正在停止…' : '正在聆聽'} · {language === 'zh-TW' ? '繁體中文' : 'English'}</h3>
      <VoiceRing size={220} state={phase === 'listening' ? 'listening' : 'processing'} stream={mic.stream} theme="auto" />
      <p role="status">{phase === 'starting' ? '正在連接語音服務與麥克風…' : draft || '請開始說話，停止後可編輯文字。'}</p>
      {phase === 'starting'
        ? <button type="button" aria-label="取消語音輸入" onClick={() => complete(run.current, false)}>取消語音輸入</button>
        : <button type="button" disabled={phase === 'stopping'} onClick={stopRecording}><Square size={16} aria-hidden="true" /> 停止並回填</button>}
    </div></div>}
  </div>
}
