# Frontend — Document Assistant

Web client for **Document Assistant**, the AI equity research copilot for **Meridian Research**. Built with React 19, TypeScript, Vite, Tailwind CSS, and Lucide icons.

---

## Features

- **Analyst Chat Interface**: Progress updates followed by answer text in chunks after validation and storage.
- **Citation Badges & Trust Drawer**: Open a citation to inspect the filing excerpt and available source details. Check the original filing before relying on a figure.
- **Financial Table Renderer**: Native Markdown table parser rendering crisp, rectangular balance sheets and revenue breakdowns with currency formatting.
- **Multi-Thread Management**: Conversation history, thread switching, and auto-generated titles persisted to Supabase Postgres.
- **Auth & Session Management**: Supabase Auth integration with protected route guards, login, and registration flows.
- **Theme Support**: Seamless Dark Mode and Light Mode toggling with custom financial-palette styling.

---

## Getting Started

Follow [local setup](../README.md#run-locally) to configure both services. See [frontend deployment](../docs/guides/deployment.md#vercel-frontend) for build settings and direct navigation to saved threads and snapshots. Run the quality checks below from `frontend/`.

## Project Structure

```text
frontend/src/
├── components/
│   ├── chat/
│   │   ├── ChatArea.tsx                 # Main message stream and scroll container
│   │   ├── ChatLayout.tsx               # Responsive layout wrapper with sidebar
│   │   ├── FinancialTable.tsx           # Formatted financial table component
│   │   ├── MessageInput.tsx             # Multiline query input with submit controls
│   │   ├── MessageItem.tsx              # Message bubble with citation chips
│   │   ├── PipelineStatusIndicator.tsx  # Retrieval/Grounding status indicator
│   │   ├── Sidebar.tsx                  # Thread drawer, search, and session info
│   │   ├── AnswerContent.tsx            # Answer formatting, tables, math and citation chips
│   │   ├── SourcePassageSheet.tsx       # Detailed filing passage modal
│   │   └── ThemeToggle.tsx              # Dark/light mode switcher
│   ├── ui/                              # Shared Tailwind UI primitives
│   └── ProtectedRoute.tsx               # Supabase Auth session gate
├── lib/                                 # API clients, auth context, Supabase client
├── pages/                               # Route views (SharedThreadPage, ChatPage, LoginPage, SignUpPage)
├── index.css                            # Core CSS variables, typography, and theme tokens
└── main.tsx                             # Application entrypoint
```

---

## Quality Checks

```bash
# Type check and production build
pnpm build

# Protocol tests
node --experimental-strip-types --test tests/chatProtocol.test.mjs

# Linting
pnpm lint
```
