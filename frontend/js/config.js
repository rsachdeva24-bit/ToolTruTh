window.TOOLTRUTH_CONFIG = {
  API_BASE_URL: ["localhost", "127.0.0.1"].includes(window.location.hostname)
    ? "http://127.0.0.1:8000"
    : "https://tooltruth.duckdns.org",
  DEMO_MODE: false,
  MAX_FILE_SIZE_MB: 25,
  GITHUB_REPO_URL: "https://github.com/rsachdeva24-bit/ToolTruTh",
  TEAM: [
    {
      name: "Tejbeer Kaur",
      role: "Team Lead",
      initials: "TK",
      photo: "assets/team/member4.jpeg"
    },
    {
      name: "Shaurya Sharma",
      role: "ML Developer",
      initials: "SS",
      photo: "assets/team/member1.jpeg"
    },
    {
      name: "Raghav Sachdeva",
      role: "Frontend Developer",
      initials: "RS",
      photo: "assets/team/member2.jpeg"
    },
    {
      name: "Vaibhav Dhiman",
      role: "Backend Developer",
      initials: "VD",
      photo: "assets/team/member3.jpeg"
    }
  ],
  STATIC_VERSIONS: [
    {
      slug: "planning",
      title: "Planning Presentation",
      version: "v1",
      date: "2026-08-11",
      authors: "Tejbeer Kaur, Shaurya Sharma, Raghav Sachdeva, Vaibhav Dhiman",
      summary: "Initial project scope, users, architecture, quality goals and technical risk register.",
      page: "v1.html",
      preview_ready: true
    }
  ]
};
