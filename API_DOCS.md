# AC Chatbot API

Use this FastAPI backend to connect the chatbot to any website frontend.
The backend returns JSON responses and does not need to render the chatbot UI.

## Base URL

Local development:

```txt
http://localhost:5000
```

Production:

```txt
https://your-backend-domain.com
```

Interactive FastAPI docs:

```txt
https://your-backend-domain.com/docs
```

## Health Check

Checks that the backend is running.

```http
GET /api/health
```

Response:

```json
{
  "status": "ok"
}
```

## API Info

Shows the available API endpoints.

```http
GET /
```

Response:

```json
{
  "name": "AC Chatbot API",
  "status": "running",
  "docs": "/docs",
  "endpoints": {
    "health": "/api/health",
    "chat": "/api/chat",
    "memories": "/api/memories?user_id=USER_ID",
    "clear_memories": "/api/memories/clear",
    "missed_questions": "/api/missed-questions",
    "answer_missed_question": "/api/missed-questions/answer"
  }
}
```

## Send Chat Message

Sends a user message to the chatbot.

Short endpoint:

```http
POST /chat
Content-Type: application/json
```

API endpoint:

```http
POST /api/chat
Content-Type: application/json
```

Request body:

```json
{
  "message": "I need an AC for a 20 square meter room",
  "user_id": "user_123",
  "conversation_id": null
}
```

Fields:

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `message` | string | yes | The user's message. |
| `user_id` | string | no | Unique user identifier from the website. Defaults to `guest`. |
| `conversation_id` | number or null | no | Existing conversation id. Use `null` for a new chat. |

Success response:

```json
{
  "response": "The chatbot reply will be here.",
  "conversation_id": 12
}
```

Error response:

```json
{
  "error": "message is required"
}
```

## Get User Conversations

Returns saved conversations for one user.

Short endpoint:

```http
GET /memories/user_123
```

API endpoint:

```http
GET /api/memories?user_id=user_123
```

Response:

```json
[
  {
    "id": 12,
    "user_id": "user_123",
    "input": "User message history",
    "diagnosis": "Bot reply history",
    "timestamp": "2026-06-01T21:30:00"
  }
]
```

## Clear User Conversations

Deletes saved conversations for one user.

Short endpoint:

```http
DELETE /memories/user_123
```

API endpoint:

```http
POST /api/memories/clear
Content-Type: application/json
```

Request body:

```json
{
  "user_id": "user_123"
}
```

Response:

```json
{
  "message": "Memory cleared"
}
```

## Get Missed Questions

Returns questions the chatbot could not answer.

```http
GET /api/missed-questions
```

Response:

```json
[
  {
    "id": 1,
    "timestamp": "2026-06-01T21:30:00",
    "user_id": "user_123",
    "language": "en",
    "question": "Can I install the AC beside a window?"
  }
]
```

## Teach Answer For Missed Question

Saves an answer for a missed question. After this, the chatbot can reply when a user asks the same or a similar question.
The saved answer is stored in `learned_answers.json`, added to `intents.json`, and removed from `missed_questions.txt`.

```http
POST /api/missed-questions/answer
Content-Type: application/json
```

Request body:

```json
{
  "question": "Can I install the AC beside a window?",
  "answer": "Yes, but keep enough clearance around the indoor and outdoor units, avoid direct heat sources, and let a technician choose the safest location.",
  "language": "en"
}
```

Response:

```json
{
  "message": "Answer saved. The chatbot can now reply to this question.",
  "intent": {
    "tag": "learned_20260601213000",
    "patterns": {
      "en": ["Can I install the AC beside a window?"],
      "ar": []
    },
    "responses": {
      "en": ["Yes, but keep enough clearance around the indoor and outdoor units, avoid direct heat sources, and let a technician choose the safest location."],
      "ar": ["Yes, but keep enough clearance around the indoor and outdoor units, avoid direct heat sources, and let a technician choose the safest location."]
    }
  }
}
```

## Frontend Example

```js
let conversationId = null;
const userId = localStorage.getItem("user_id") || crypto.randomUUID();
localStorage.setItem("user_id", userId);

async function sendMessage(message) {
  const response = await fetch("http://localhost:8000/chat", {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify({
      message,
      user_id: userId,
      conversation_id: conversationId
    })
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.error || "Chat request failed");
  }

  conversationId = data.conversation_id;
  return data.response;
}
```

## Notes For Frontend Team

- Store `user_id` in the website session, auth profile, cookie, or local storage.
- Store `conversation_id` while the user is continuing the same chat.
- Send `conversation_id: null` to start a new chat.
- Never expose backend secrets or AI API keys in frontend code.
- In production, replace `http://localhost:5000` with the deployed backend URL.
- Protect missed-question management routes before exposing them in production.
- To make the chatbot answer a missed question correctly, first fetch `/api/missed-questions`, then send the correct answer to `/api/missed-questions/answer`.
