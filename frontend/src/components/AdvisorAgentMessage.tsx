import type { ReactNode } from 'react'
import { BotAvatar } from 'bot-avatars'

interface AdvisorAgentMessageProps {
  children: ReactNode
  className?: string
  working?: boolean
}

export function AdvisorAgentMessage({ children, className = '', working = false }: AdvisorAgentMessageProps) {
  const messageClassName = ['advisor-message', 'advisor-message-agent', className].filter(Boolean).join(' ')

  return (
    <div className="advisor-agent-row">
      <BotAvatar
        className="advisor-agent-avatar"
        type="ghost"
        state={working ? 'working' : 'default'}
        size={48}
        shading="plastic"
        interactive={false}
        aria-label={working ? 'Exchangent Agent，正在整理回答' : 'Exchangent Agent'}
      />
      <div className={messageClassName}>
        <p className="advisor-message-label">Exchangent Agent</p>
        {children}
      </div>
    </div>
  )
}
