package com.namma.agent

import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest

/** A stand-in Namma Agent server with realistic data, for screen tests. */
class FakeAgent {
    val server = MockWebServer()
    val requests = mutableListOf<String>()
    /** Phase 19: when set, a `user_input` on the socket is answered with this reply. */
    @Volatile var answerWith: String? = null
    val sentTexts = mutableListOf<String>()

    private val question = """{"id":"q7f3a91","qtype":"single","prompt":"Which part of attention decides **how much** each word matters?","options":["The value vectors","The softmax of query·key scores","The positional encoding"]}"""

    private val questionEscaped = question.replace("\"", "\\\"")

    private val routes: Map<String, String> = mapOf(
        "/api/config" to """{"assistant_name":"Jarvis","model":"Claude Sonnet 5.5","model_id":"m1","model_name":"claude-sonnet-5-5","provider":["anthropic"],"version":"2.4.0","persona":"core"}""",
        "/api/runs" to """{"runs":[
            {"id":"r1","parent_id":null,"kind":"delegate","role":"researcher","depth":0,"name":"Attention papers","goal":"Find the original attention paper and two good explainers","status":"running","current_tool":"web_search","steps":3,"summary":"","error":"","session_id":"s1","created_at":"2026-11-28T06:41:00Z","meta":{"trail":[{"tool":"web_search","args":"{\"query\":\"attention is all you need\"}","status":"ok","result":"6 results"},{"tool":"web_search","args":"{\"query\":\"attention explainer\"}","status":"running"}]}},
            {"id":"r2","parent_id":null,"kind":"delegate","role":"researcher","depth":0,"name":"Quiz ideas","goal":"Draft three quiz questions about softmax","status":"completed","current_tool":"","steps":1,"summary":"1. What does softmax do to scores?","error":"","session_id":"s1","created_at":"2026-11-28T06:40:30Z","meta":{"stats":{"tokens":900,"seconds":4.2}}}]}""",
        "/api/configured_models" to """{"models":[{"id":"m1","label":"Claude Sonnet 5.5","provider":"anthropic","model":"claude-sonnet-5-5"},{"id":"m2","label":"Claude Opus 5.5","provider":"anthropic","model":"claude-opus-5-5"}]}""",
        "/api/active_model" to """{"model_id":"m1"}""",
        "/api/sessions" to """{"sessions":[
            {"id":"s1","title":"How transformers pay attention","updated_at":"2026-11-28T06:40:00+00:00","model":""},
            {"id":"s2","title":"Trip plan: Coorg weekend","updated_at":"2026-11-27T18:10:00+00:00"},
            {"id":"s3","title":"Fix the flaky CI job","updated_at":"2026-11-26T09:00:00+00:00","summary":"Pinned the node version and retried the cache step"},
            {"id":"s4","title":"Monthly budget review","updated_at":"2026-11-20T12:00:00+00:00"},
            {"id":"s5","title":"Gift ideas for Amma","updated_at":"2026-11-02T12:00:00+00:00"}]}""",
        "/api/sessions/s1" to """{"session_id":"s1","title":"How transformers pay attention","model":"m1",
            "room":{"id":"magister","role":"Magister","title":"Teacher","room":"learning"},
            "topic":{"id":"t1","title":"How neural networks learn","module":"Attention"},
            "questions":{},"todos":[],
            "turns":[
             {"id":1,"role":"user","content":"Explain attention like I'm new to this"},
             {"id":2,"role":"assistant","content":"## Attention in one picture\n\nEach word asks a **question** (its *query*) and every other word offers a **label** (its *key*). The better they match, the more that word's *value* flows in.\n\n- Score every pair with `q · k`\n- Turn scores into weights with **softmax**\n- Mix the values by those weights\n\n| Step | What it does |\n|---|---|\n| Score | How related are two words? |\n| Softmax | Make the scores sum to 1 |\n| Mix | Blend the values |\n\n| Problem | What it looks like | Typical fix |\n|---|---|---|\n| Bad chunking | The right fact is split across chunks | Split by headings/meaning; add overlap |\n| Too little context | Answer lacks needed details | Increase top-${'$'}k${'$'} or use reranking |\n| Stale index | Answer cites an old policy | Re-index changed documents |\n\n```python\nweights = softmax(Q @ K.T / sqrt(d))\nout = weights @ V\n```","meta":{"steps":[{"kind":"tool","tool":"render_diagram","ok":true,"summary":"diagram saved"},{"kind":"tool","tool":"recall_facts","ok":true,"summary":"2 facts"}]}},
             {"id":3,"role":"assistant","content":"Quick check before we move on:\n\n```question\n$questionEscaped\n```"}]}""",
        "/api/projects" to """{"projects":[
            {"id":"p1","name":"Namma website","description":"Landing page, docs and the download flow","chat_count":6,"updated_at":"2026-11-28T05:00:00+00:00"},
            {"id":"p2","name":"Home server","description":"Oracle Cloud VM: Caddy, backups, monitoring","chat_count":3,"updated_at":"2026-11-25T05:00:00+00:00"},
            {"id":"p3","name":"Thesis","description":"","chat_count":12,"updated_at":"2026-11-10T05:00:00+00:00"}]}""",
        "/api/projects/p1" to """{"project":{"id":"p1","name":"Namma website","description":"Landing page, docs and the download flow"},
            "sessions":[{"id":"ps1","title":"Hero section copy","updated_at":"2026-11-28T05:00:00+00:00"},{"id":"ps2","title":"Docs search","updated_at":"2026-11-27T05:00:00+00:00"}],
            "documents":[{"id":"d1","name":"brand-guide.pdf","status":"ready","chunk_count":42},{"id":"d2","name":"notes.md","status":"flagged"}],
            "memory":[{"id":5,"content":"Deploys go out on Fridays","created_at":"2026-11-20T05:00:00+00:00"}]}""",
        "/api/projects/p1/agent" to """{"workspace":"/home/ubuntu/namma-site","exists":true,"stack":["vite","react","tailwind"],"checks":{"test":"npm test"},
            "agents":[{"id":"faber","role":"Faber","title":"Build","description":"Reads, edits, runs checks and commits in the workspace.","room":"projects","tools":[]},
                      {"id":"mensor","role":"Mensor","title":"Plan","description":"Explores and writes a plan before any change.","room":"projects","tools":[]}]}""",
        "/api/learning" to """{"topics":[
            {"id":"t1","title":"How neural networks learn","depth":"solid","plan":[{"id":"a","title":"Neurons","status":"done"},{"id":"b","title":"Attention","status":"todo"}],"progress":{"done":3,"total":7,"current_module":"b"}},
            {"id":"t2","title":"Personal finance basics","depth":"curious","plan":[],"progress":{"done":0,"total":0}}]}""",
        "/api/learning/t1" to """{"topic":{"id":"t1","title":"How neural networks learn","depth":"solid","session_id":"lt1",
            "plan":[{"id":"a","title":"Neurons and weights","summary":"What a single neuron computes","status":"done"},
                    {"id":"b","title":"Loss and gradients","summary":"Measuring error and the slope downhill","status":"done"},
                    {"id":"c","title":"Backpropagation","summary":"Sending blame backwards","status":"done"},
                    {"id":"d","title":"Attention","summary":"Letting words look at each other","status":"todo"},
                    {"id":"e","title":"Transformers","summary":"Stacking attention into a model","status":"todo"}],
            "progress":{"done":3,"total":5,"current_module":"d"}},
            "insights":{"understanding":0.72,"analysis":"Strong on the maths of gradients; mixes up keys and values.","strengths":["gradients","chain rule"],"gaps":["keys vs values"],"quiz":{"total":9,"correct":7}}}""",
        "/api/personas" to """{"active":"core","assistant_name":"Jarvis","personas":[
            {"id":"core","name":"Core","title":"","tone":"warm, direct, practical","best_for":"everyday help","source":"builtin","portrait":""},
            {"id":"augustus","name":"Augustus","title":"Princeps","tone":"calm, methodical","best_for":"organising projects, schedules and budgets","source":"builtin","portrait":""},
            {"id":"seneca","name":"Seneca","title":"Stoic","tone":"candid, encouraging","best_for":"advice, letters and hard decisions","source":"builtin","portrait":""},
            {"id":"coach","name":"Coach Rhea","title":"","tone":"blunt, energetic","best_for":"keeping me accountable","source":"user","portrait":""}]}""",
        "/api/rooms/catalog" to """{"agents":[
            {"id":"magister","role":"Magister","title":"Teacher","room":"learning","description":"Teaches one module at a time: visuals, questions, feedback, mastery.","tools":[{"name":"ask_question","available":true}]},
            {"id":"faber","role":"Faber","title":"Build","room":"projects","description":"The coding agent: reads, edits, runs checks and commits.","tools":[{"name":"code_edit","available":true}]}]}""",
        "/api/devices" to """{"me":"dv1","master_token":true,"pending_codes":0,
            "urls":{"public":"https://agent.example.com","lan":[],"best":"https://agent.example.com","bound":"0.0.0.0:8000","reachable":true},
            "devices":[{"id":"dv1","name":"Pixel 9","platform":"android","last_seen":1795000000,"last_ip":"10.0.0.5"},
                       {"id":"dv2","name":"Work laptop (desktop)","platform":"desktop","last_seen":1794990000,"last_ip":"203.0.113.4"}]}""",
        "/api/devices/inbox" to """{"notifications":[{"id":3,"created":1795000000,"title":"📋 Morning brief","body":"Rain after 4pm. Two meetings: design review 11:00, 1:1 at 15:30.","kind":"message"}]}""",
        // A chat whose turn is still running (server/live_turns.py): reopening it must show its progress.
        "/api/sessions/s9" to """{"session_id":"s9","title":"BGMI eSports news","model":"m1","questions":{},
            "todos":[{"content":"Search recent tournaments","status":"completed"},{"content":"Summarise results","status":"in_progress"}],
            "turns":[{"id":90,"role":"user","content":"What's happening in BGMI eSports?"}],
            "live":{"running":true,"turn_ref":"t9","text":"Checking the latest events",
              "steps":[{"kind":"thinking","text":"The user wants recent esports news."},
                       {"kind":"tool","tool":"web_search","args":{"query":"BGMI 2026"},"state":"running","call_id":"c1"}],
              "approvals":[{"id":"7","tool":"run_shell","args":{"command":"ls"}}]}}""",
        "/api/onboarding" to """{"needed":false,"show_provider_onboarding":false,"models_configured":2}""",
        "/api/configured_providers" to """{"providers":[{"id":"anthropic","label":"Anthropic","type":"anthropic","api_key_env":"ANTHROPIC_API_KEY","key_set":true}]}""",
        "/api/settings" to """{"config":{"conversation":{"default_mode":"agent","auto_approve":false,"tool_loop_limit":40},"provider":{"max_tokens":8192,"temperature":0.3,"timeout_s":60},"browser":{"preferred":"auto"}},"env_set":{"NAMMA_TELEGRAM_TOKEN":true}}""",
        "/api/memory/graph" to """{"ok":true,"counts":{"nodes":7,"edges":7},"nodes":[
            {"id":"me","label":"You","type":"person","is_self":true,"degree":4,"score":1.0},
            {"id":"amma","label":"Amma","type":"person","degree":1,"score":0.5},
            {"id":"blr","label":"Bengaluru","type":"place","degree":2,"score":0.6},
            {"id":"site","label":"Namma website","type":"project","degree":2,"score":0.7},
            {"id":"react","label":"React","type":"technology","degree":1,"score":0.3},
            {"id":"oci","label":"Oracle Cloud","type":"organization","degree":1,"score":0.35},
            {"id":"coorg","label":"Coorg","type":"place","degree":1,"score":0.25}],
            "edges":[{"source":"me","target":"amma","rel":"parent_of","relation":"parent of"},
                     {"source":"me","target":"blr","rel":"lives_in","relation":"lives in"},
                     {"source":"me","target":"site","rel":"works_on","relation":"works on"},
                     {"source":"site","target":"react","rel":"uses","relation":"uses"},
                     {"source":"site","target":"oci","rel":"hosted_on","relation":"hosted on"},
                     {"source":"me","target":"coorg","rel":"visited","relation":"visited"},
                     {"source":"coorg","target":"blr","rel":"near","relation":"near"}]}""",
        "/api/memory/status" to """{"items":214,"entities":58,"relations":131}""",
        // Phase 16.8: automations with their run stats, and their run history.
        "/api/routines" to """{"routines":[
            {"id":1,"name":"Morning brief","prompt":"Summarise my calendar and the top AI news","enabled":true,
             "last_status":"failed","last_run_at":1795000000,"last_duration_ms":1300,"next_run_at":1795050000,"success_rate":0.64,"runs":11},
            {"id":2,"name":"Weekly review","prompt":"Review my week","enabled":false,"last_status":"failed",
             "paused_reason":"Paused after 3 failed runs in a row","last_run_at":1794700000,"success_rate":0,"runs":3}]}""",
        "/api/watchers" to """{"watchers":[
            {"id":4,"name":"Invoice PDFs","intent":"tell me when an invoice lands","enabled":true,
             "last_status":"succeeded","last_run_at":1794990000,"last_duration_ms":900,"success_rate":1.0,"runs":2}]}""",
        "/api/automations/runs" to """{"limit":25,"offset":0,"runs":[
            {"id":"a1","kind":"routine","automation_id":"1","name":"Morning brief","trigger":"manual","status":"failed",
             "started_at":1795000000,"finished_at":1795000001.3,"duration_ms":1300,"error":"401 invalid api key","summary":"",
             "gate_decision":"","gate_reason":"","session_id":"","tool_steps":0,"tokens_in":0,"tokens_out":0,"cost":null,"delivery":null},
            {"id":"a2","kind":"routine","automation_id":"1","name":"Morning brief","trigger":"schedule","status":"succeeded",
             "started_at":1794913200,"finished_at":1794913212.4,"duration_ms":12400,"error":"","summary":"Two meetings, one moved to 3 pm.",
             "session_id":"s1","tool_steps":3,"tokens_in":8800,"tokens_out":540,"cost":0.0037,
             "delivery":[{"channel":"telegram","ok":true,"error":""},{"channel":"whatsapp","ok":false,"error":"not ready"}]},
            {"id":"a3","kind":"watcher","automation_id":"4","name":"Invoice PDFs","trigger":"event","status":"gated_out",
             "started_at":1794990000,"duration_ms":700,"gate_decision":"ignore","gate_reason":"only a temporary download file",
             "summary":"New file: ~tmp.pdf"}]}""",
        "/api/automations/runs/a2" to """{"id":"a2","kind":"routine","automation_id":"1","name":"Morning brief","trigger":"schedule",
            "status":"succeeded","started_at":1794913200,"duration_ms":12400,"error":"","summary":"Two meetings, one moved to 3 pm.",
            "reply":"Two meetings today, one moved to **3 pm**.","steps":[{"kind":"tool","name":"calendar_list"},{"kind":"tool","name":"web_search"}],
            "session_id":"s1","tool_steps":3,"tokens_in":8800,"tokens_out":540,"cost":0.0037,
            "delivery":[{"channel":"telegram","ok":true,"error":""},{"channel":"whatsapp","ok":false,"error":"not ready"}]}""",
        "/api/memory/core" to """{"ok":true,"user":{"pct":34,"entries":[{"id":1,"text":"Prefers short answers with examples"},{"id":2,"text":"Lives in Bengaluru"}]},"agent":{"pct":12,"entries":[{"id":3,"text":"Ask before running destructive commands"}]}}""",
    )

    fun start(): String {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.path.orEmpty().substringBefore('?')
                synchronized(requests) { requests += "${request.method} $path" }
                if (path == "/ws") {
                    return MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                        override fun onOpen(webSocket: WebSocket, response: Response) {
                            webSocket.send("""{"type":"hello","boot":"b1","seq":0}""")
                        }
                        override fun onMessage(webSocket: WebSocket, text: String) {
                            val reply = answerWith ?: return
                            val msg = com.namma.agent.data.JsonCodec.parseToJsonElement(text) as? kotlinx.serialization.json.JsonObject ?: return
                            if (msg["type"]?.toString()?.trim('"') != "user_input") return
                            synchronized(sentTexts) { sentTexts += (msg["text"] as kotlinx.serialization.json.JsonPrimitive).content }
                            val ref = (msg["client_ref"] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content
                            val sid = (msg["session_id"] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content ?: "qs1"
                            webSocket.send("""{"type":"session_started","session_id":"$sid","client_ref":${if (ref == null) "null" else "\"$ref\""}}""")
                            webSocket.send("""{"type":"token","session_id":"$sid","text":"${reply.take(5)}"}""")
                            webSocket.send("""{"type":"turn_result","session_id":"$sid","content":"$reply"}""")
                        }
                    })
                }
                if (path == "/api/upload") return MockResponse().setHeader("Content-Type", "application/json")
                    .setBody("""{"path":"C:/uploads/screen.jpg"}""")
                val body = routes[path] ?: "{}"
                return MockResponse().setHeader("Content-Type", "application/json").setBody(body)
            }
        }
        server.start()
        return server.url("/").toString().trimEnd('/')
    }

    fun stop() = runCatching { server.shutdown() }
}
