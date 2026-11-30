// Current delivery status. Dates retain the original planned windows, not actual completion dates.
window.TOOLTRUTH_MILESTONES = {
  "updated": "30 November 2026",
  "phases": [
    {
      "n": 1,
      "title": "Research and System Design",
      "weeks": "Weeks 1\u20133",
      "desc": "Architecture, typed evidence schemas, and domain state machines are implemented.",
      "items": [
        {
          "title": "Literature review and architecture",
          "complete": true
        },
        {
          "title": "Typed schemas",
          "complete": true
        },
        {
          "title": "Versioned state machines",
          "complete": true
        }
      ],
      "start": "2026-08-10",
      "end": "2026-08-30",
      "status": "complete"
    },
    {
      "n": 2,
      "title": "Gateway and Evidence Store",
      "weeks": "Weeks 4\u20136",
      "desc": "The gateway records decisions, evidence provenance, timestamps, and state versions. Local history was migrated to hosted PostgreSQL.",
      "items": [
        {
          "title": "Tool-call gateway",
          "complete": true
        },
        {
          "title": "Persistent evidence and provenance",
          "complete": true
        },
        {
          "title": "State versions and timestamps",
          "complete": true
        },
        {
          "title": "Hosted PostgreSQL migration",
          "complete": true
        }
      ],
      "start": "2026-08-31",
      "end": "2026-09-20",
      "status": "complete"
    },
    {
      "n": 3,
      "title": "Simulators, Faults and Live Integrations",
      "weeks": "Weeks 7\u20139",
      "desc": "E-commerce and DevOps demos support controlled faults. Live Shopify and Beds24 replace the earlier flight-booking demo.",
      "items": [
        {
          "title": "E-commerce and DevOps simulators",
          "complete": true
        },
        {
          "title": "Controlled fault injection",
          "complete": true
        },
        {
          "title": "Shopify stock checks and order creation",
          "complete": true
        },
        {
          "title": "Beds24 room checks and booking creation",
          "complete": true
        }
      ],
      "start": "2026-09-21",
      "end": "2026-10-11",
      "status": "complete"
    },
    {
      "n": 4,
      "title": "Temporal Verification Engine",
      "weeks": "Weeks 10\u201312",
      "desc": "Verification covers freshness, conflicting evidence, ordering, state transitions, and competing claims. Write requests use a durable idempotency ledger.",
      "items": [
        {
          "title": "Freshness and conflict checks",
          "complete": true
        },
        {
          "title": "Ordering and legal-state checks",
          "complete": true
        },
        {
          "title": "Concurrent room-claim protection",
          "complete": true
        },
        {
          "title": "Idempotency and uncertain-write guards",
          "complete": true
        },
        {
          "title": "Simulated partial-failure and retry checks",
          "complete": true
        }
      ],
      "start": "2026-10-12",
      "end": "2026-11-01",
      "status": "complete"
    },
    {
      "n": 5,
      "title": "SDK, API and Web Interface",
      "weeks": "Weeks 13\u201315",
      "desc": "The Python SDK, REST API, chat tools, evidence explorer, and downloadable decision certificates are implemented.",
      "items": [
        {
          "title": "Python SDK and REST API",
          "complete": true
        },
        {
          "title": "Chat tools for live inventory and verified writes",
          "complete": true
        },
        {
          "title": "Evidence explorer and decision certificates",
          "complete": true
        },
        {
          "title": "Google sign-in with an admin email allowlist",
          "complete": true
        }
      ],
      "start": "2026-11-02",
      "end": "2026-11-22",
      "status": "complete"
    },
    {
      "n": 6,
      "title": "Benchmark and Comparative Evaluation",
      "weeks": "Weeks 13\u201316",
      "desc": "Completed a reproducible evaluation of five approaches on the 50 current demo tasks, with three isolated repetitions: 750 executions. The report includes measured results, comparative analysis, and explicit limitations.",
      "items": [
        {
          "title": "50 tasks in the current web benchmark",
          "complete": true
        },
        {
          "title": "Five comparison modes",
          "complete": true
        },
        {
          "title": "Metrics and stored benchmark results",
          "complete": true
        },
        {
          "title": "Final comparative analysis and write-up",
          "complete": true
        }
      ],
      "start": "2026-11-02",
      "end": "2026-11-29",
      "status": "complete",
      "report": "benchmark/evaluation.html"
    },
    {
      "n": 7,
      "title": "Final Validation and Deployment",
      "weeks": "Weeks 16\u201317",
      "desc": "Render hosting, the custom domain, database migration, and setup documentation are delivered. Final browser review, performance validation, and presentation rehearsal remain.",
      "items": [
        {
          "title": "Render hosting and teamtooltruth.cv",
          "complete": true
        },
        {
          "title": "Database migration and setup documentation",
          "complete": true
        },
        {
          "title": "Automated integration and regression checks",
          "complete": true
        },
        {
          "title": "Final browser and performance validation",
          "complete": false
        },
        {
          "title": "Presentation rehearsal and final submission",
          "complete": false
        }
      ],
      "start": "2026-11-30",
      "end": "2026-12-13",
      "status": "in_progress"
    }
  ]
};
