import { Chat } from './components/Chat'
import { DocumentReview } from './components/DocumentReview'
import { ProfileForm } from './components/ProfileForm'
import { Recommendations } from './components/Recommendations'

export default function App() {
  return (
    <main className="shell">
      <header>
        <p className="eyebrow">NLP 課程專題 · 專案骨架</p>
        <h1>Exangent</h1>
        <p>交換學校推薦與證據問答</p>
        <p className="notice">目前僅建立檔案架構。上傳、推薦與問答尚未實作。</p>
      </header>
      <div className="grid">
        <ProfileForm />
        <DocumentReview />
        <Recommendations />
        <Chat />
      </div>
    </main>
  )
}
