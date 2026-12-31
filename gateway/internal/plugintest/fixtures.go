package plugintest

// The plugins the sentinel's tests install. Names, tools and arguments are synthetic stand-ins shaped like the servers
// the product ships (a clock, a mail server, the Google Workspace server, a filesystem server); no account, address or
// path in them is a real one.

func strs(names ...string) map[string]any {
	out := map[string]any{}
	for _, name := range names {
		out[name] = map[string]any{"type": "string"}
	}
	return out
}

func merge(parts ...map[string]any) map[string]any {
	out := map[string]any{}
	for _, part := range parts {
		for k, v := range part {
			out[k] = v
		}
	}
	return out
}

// Time is a clock: no host, two reads.
func Time() *Plugin {
	return &Plugin{Name: "time", Tools: []Tool{
		{Name: "get_current_time", ReadOnly: true, Properties: strs("timezone")},
		{Name: "convert_time", ReadOnly: true, Properties: strs("source_timezone", "time", "target_timezone")},
	}}
}

// GmailMCP is a mail server with one host: three reads, a draft that is a write (a draft is not a send), and tools the owner keeps off.
func GmailMCP() *Plugin {
	p := &Plugin{Name: "gmail-mcp", Hosts: []string{"gmail.googleapis.com"}, Postures: map[string]string{}}
	p.Tools = []Tool{
		{Name: "list_accounts", ReadOnly: true},
		{Name: "list_labels", ReadOnly: true, Properties: strs("account")},
		{Name: "search_messages", ReadOnly: true, Properties: strs("account", "query", "max_results")},
		{Name: "read_message", ReadOnly: true, Properties: merge(strs("account", "message_id", "max_body_chars"),
			map[string]any{"format": map[string]any{"type": "string", "default": "full"}})},
		{Name: "create_draft", Direction: "write", Properties: strs("account", "to", "subject", "body", "cc", "bcc", "html",
			"reply_to_message_id", "reply_all", "from_addr")},
	}
	for _, hidden := range []string{"bulk_action", "create_filter", "delete_filter", "modify_labels", "trash"} {
		p.Tools = append(p.Tools, Tool{Name: hidden, Properties: strs("account", "message_id")})
		p.Postures[hidden] = "off"
	}
	return p
}

// Google is a stand-in for the Google Workspace server's tools for Gmail and Calendar as the console pins them (the real list
// replaces it when the checked entry is pinned): the reads are labelled read-only and start at Allow and read, the mail tools
// that change something are sends, except a draft (a write, as the checked entry has it), and the calendar's are writes, and all of them start at Ask. A send stays at Ask
// for good (#102): the sentinel reads an Allow on one as a refusal.
func Google() *Plugin {
	return &Plugin{
		Name:  "google-workspace",
		Hosts: []string{"gmail.googleapis.com", "www.googleapis.com"},
		Tools: []Tool{
			{Name: "search_gmail_messages", ReadOnly: true, Description: "Search the owner's mail.",
				Properties: merge(strs("query", "page_token"), map[string]any{"page_size": map[string]any{"type": "integer", "default": 10}})},
			{Name: "get_gmail_message_content", ReadOnly: true, Properties: strs("message_id")},
			{Name: "get_gmail_messages_content_batch", ReadOnly: true, Properties: merge(
				map[string]any{"message_ids": map[string]any{"type": "array"}},
				map[string]any{"format": map[string]any{"type": "string", "enum": []any{"full", "metadata"}, "default": "full"}})},
			{Name: "get_gmail_thread_content", ReadOnly: true, Properties: strs("thread_id")},
			{Name: "list_gmail_labels", ReadOnly: true},
			{Name: "list_gmail_filters", ReadOnly: true},
			{Name: "draft_gmail_message", Description: "Create a draft.", Direction: "write", CardRequires: []string{"to"},
				Properties: strs("to", "cc", "bcc", "subject", "body", "thread_id")},
			{Name: "send_gmail_message", Description: "Send a message.", Properties: strs("to", "cc", "bcc", "subject", "body", "thread_id")},
			{Name: "modify_gmail_message_labels", Properties: merge(strs("message_id"),
				map[string]any{"add_label_ids": map[string]any{"type": "array"}, "remove_label_ids": map[string]any{"type": "array"}})},
			{Name: "create_gmail_filter", Properties: strs("criteria", "action")},
			{Name: "delete_gmail_filter", Properties: strs("filter_id")},
			{Name: "list_calendars", ReadOnly: true},
			{Name: "get_events", ReadOnly: true, Properties: strs("calendar_id", "time_min", "time_max")},
			{Name: "create_event", Direction: "write", Properties: merge(strs("summary", "start_time", "end_time", "description"),
				map[string]any{"attendees": map[string]any{"type": "array"}})},
			{Name: "modify_event", Direction: "write", Properties: strs("event_id", "summary", "start_time", "end_time")},
			{Name: "delete_event", Direction: "write", Properties: strs("event_id")},
		},
	}
}

// Files is a filesystem server: no host, readers that start at Allow and writers that start at Ask.
func Files() *Plugin {
	return &Plugin{Name: "filesystem", Tools: []Tool{
		{Name: "read_text_file", ReadOnly: true, Properties: strs("path")},
		{Name: "list_directory", ReadOnly: true, Properties: strs("path")},
		{Name: "write_file", Properties: strs("path", "content")},
		{Name: "move_file", Properties: strs("source", "destination")},
	}}
}
