import { useLocation, useParams } from "react-router-dom"
import { ChatArea } from "@/components/chat/ChatArea"

export function ChatPage() {
  const { threadId } = useParams()
  const location = useLocation()
  // Promoting a draft must keep its in-flight reply. Other visits start fresh.
  const key = threadId ? location.state?.draftKey ?? threadId : location.key
  return <ChatArea key={key} threadId={threadId} />
}
