import { useEffect, useRef, useState, type MouseEvent } from "react"

export function useSidebarResize(onToggleCollapse?: () => void) {
  // Resizable sidebar width with localStorage persistence (clamped 200px - 500px, default 280px)
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    if (typeof window !== "undefined") {
      const saved = localStorage.getItem("sidebar_width")
      if (saved) {
        const parsed = parseInt(saved, 10)
        if (!isNaN(parsed) && parsed >= 200 && parsed <= 500) {
          return parsed
        }
      }
    }
    return 280
  })
  const dragOffset = useRef(0)
  const [isResizing, setIsResizing] = useState(false)

  // Drag-to-resize listener with snap-to-collapse
  useEffect(() => {
    if (!isResizing) return

    function handleMouseMove(e: globalThis.MouseEvent) {
      // If user drags much slimmer (< 150px), snap-close the sidebar
      if (e.clientX - dragOffset.current < 150) {
        setIsResizing(false)
        if (onToggleCollapse) {
          onToggleCollapse()
        }
        return
      }

      // Otherwise clamp width between 200px and 500px
      const newWidth = Math.min(Math.max(e.clientX - dragOffset.current, 200), 500)
      setSidebarWidth(newWidth)
    }

    function handleMouseUp(e: globalThis.MouseEvent) {
      setIsResizing(false)
      if (e.clientX - dragOffset.current < 150) {
        if (onToggleCollapse) {
          onToggleCollapse()
        }
      } else {
        const finalWidth = Math.min(Math.max(e.clientX - dragOffset.current, 200), 500)
        setSidebarWidth(finalWidth)
        localStorage.setItem("sidebar_width", String(finalWidth))
      }
    }

    document.body.style.cursor = "col-resize"
    document.body.style.userSelect = "none"

    function stopResize() { setIsResizing(false) }
    window.addEventListener("blur", stopResize)
    window.addEventListener("mousemove", handleMouseMove)
    window.addEventListener("mouseup", handleMouseUp)

    return () => {
      document.body.style.cursor = ""
      document.body.style.userSelect = ""
      window.removeEventListener("blur", stopResize)
      window.removeEventListener("mousemove", handleMouseMove)
      window.removeEventListener("mouseup", handleMouseUp)
    }
  }, [isResizing, onToggleCollapse])

  function handleStartResize(e: MouseEvent) {
    if (e.button !== 0) return
    dragOffset.current = e.clientX - sidebarWidth
    setIsResizing(true)
  }

  function handleResetResize() {
    setSidebarWidth(280)
    localStorage.setItem("sidebar_width", "280")
  }

  return { sidebarWidth, setSidebarWidth, isResizing, handleStartResize, handleResetResize }
}
