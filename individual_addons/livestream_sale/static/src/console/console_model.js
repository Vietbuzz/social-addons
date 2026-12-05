import { proxy } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime } from "@web/core/l10n/dates";

const vnd = new Intl.NumberFormat("vi-VN");
const EXPIRING_HOURS = 6; // "window ends soon" filter of the conversations tab

const PLATFORMS = {
    facebook: { label: "FB", cls: "o_ls_pf_facebook", title: "Facebook" },
    instagram: { label: "IG", cls: "o_ls_pf_instagram", title: "Instagram" },
    simulator: { label: "SIM", cls: "o_ls_pf_simulator", title: "Simulator" },
};

export function platformInfo(platform) {
    return PLATFORMS[platform] || { label: (platform || "?").slice(0, 3).toUpperCase(), cls: "o_ls_pf_simulator", title: platform };
}

export function formatVnd(amount) {
    return `${vnd.format(Math.round(amount || 0))} đ`;
}

/**
 * Shared state + server calls of the operator console. Panels receive this
 * object as `model` prop and only read `model.state` / call its methods.
 */
export class ConsoleModel {
    constructor({ orm, notification, store }) {
        this.orm = orm;
        this.notification = notification;
        this.store = store;
        this.state = proxy({
            loaded: false,
            sessions: [],
            session: null,
            canSimulate: false,
            defaultDeposit: 0,
            comments: [],
            bankTransactions: [],
            tagFilter: false, // false = all, "__none__" = without tag, else code
            search: "",
            activeCommentId: false,
            panel: null, // result of livestream.console.order_panel
            thread: null, // mail.thread of the open conversation
            form: { lines: [], phone: "", name: "", street: "", deposit: 0 },
            highlight: {},
            unseen: {}, // session id -> new comments while viewing another source
            leftTab: "comments", // "comments" | "conversations"
            conversations: [],
            convFilter: "all", // "all" | "unread" | "no_order" | "expiring"
            activeCustomerId: false,
            productResults: [],
            busy: false,
            mobileTab: "comments",
        });
    }

    // ------------------------------------------------------------------
    // Loading
    // ------------------------------------------------------------------
    async load(sessionId) {
        const seq = (this._loadSeq = (this._loadSeq || 0) + 1);
        const data = await this.orm.call("livestream.console", "load", [sessionId || "all"]);
        if (seq !== this._loadSeq) {
            return; // a newer source selection is already loading
        }
        Object.assign(this.state, {
            loaded: true,
            sessions: data.sessions,
            session: data.session,
            canSimulate: data.can_simulate,
            defaultDeposit: data.default_deposit,
            tokenAlerts: data.token_alerts || [],
            comments: data.comments,
            conversations: data.conversations || [],
            bankTransactions: data.bank_transactions,
            tagFilter: false,
            activeCommentId: false,
            activeCustomerId: false,
            panel: null,
            thread: null,
            productResults: [],
        });
        if (data.session?.id === "all") {
            this.state.unseen = {};
        } else if (data.session) {
            delete this.state.unseen[data.session.id];
        }
    }

    get isAll() {
        return this.state.session?.id === "all";
    }

    _watchesAccount(accountId) {
        return Boolean(this.state.session?.account_ids?.includes(accountId));
    }

    _rememberSession(item) {
        if (!this.state.sessions.some((s) => s.id === item.session_id)) {
            this.state.sessions.unshift({
                id: item.session_id,
                name: item.session_name,
                state: "live",
                platform: item.platform,
                source_type: item.source_type,
            });
        }
    }

    async loadMoreComments() {
        const s = this.state;
        if (!s.session || !s.comments.length) {
            return;
        }
        const lastId = Math.min(...s.comments.map((c) => c.id));
        const tag = s.tagFilter && s.tagFilter !== "__none__" ? s.tagFilter : false;
        const more = await this.orm.call("livestream.console", "load_more_comments", [
            s.session.id,
            lastId,
            tag,
        ]);
        s.comments.push(...more.filter((c) => !s.comments.some((x) => x.id === c.id)));
    }

    get filteredComments() {
        const { comments, tagFilter, search } = this.state;
        const q = search.trim().toLowerCase();
        return comments.filter((c) => {
            if (tagFilter === "__none__" && c.tag_code) {
                return false;
            }
            if (tagFilter && tagFilter !== "__none__" && c.tag_code !== tagFilter) {
                return false;
            }
            return !q || c.customer_name.toLowerCase().includes(q) || c.message.toLowerCase().includes(q);
        });
    }

    get filteredConversations() {
        const { conversations, convFilter, search } = this.state;
        const q = search.trim().toLowerCase();
        const soon = Date.now() + EXPIRING_HOURS * 3600 * 1000;
        return conversations.filter((c) => {
            if (convFilter === "unread" && !c.unread) {
                return false;
            }
            if (convFilter === "no_order" && c.has_order) {
                return false;
            }
            if (
                convFilter === "expiring" &&
                !(c.window_state === "open" && deserializeDateTime(c.window_expires_at).toMillis() <= soon)
            ) {
                return false;
            }
            return !q || c.customer_name.toLowerCase().includes(q) || (c.preview || "").toLowerCase().includes(q);
        });
    }

    get unreadCount() {
        return this.state.conversations.filter((c) => c.unread).length;
    }

    get activeChannelId() {
        return this.state.panel?.channel?.id || false;
    }

    tagCount(code) {
        return this.state.comments.filter((c) => c.tag_code === code).length;
    }

    // ------------------------------------------------------------------
    // Bus
    // ------------------------------------------------------------------
    onCommentNotification(payload) {
        const s = this.state;
        if (!s.session) {
            return;
        }
        if (this.isAll && !s.session.account_ids.includes(payload.account_id)) {
            s.session.account_ids.push(payload.account_id); // a new source of a newly active account
        }
        for (const item of payload.items) {
            if (item.session_state !== "live") {
                continue; // ended live/post: not part of the open sources
            }
            this._rememberSession(item);
            if (!this.isAll && item.session_id !== s.session.id) {
                const known = s.comments.some((c) => c.id === item.id);
                if (!known) {
                    s.unseen[item.session_id] = (s.unseen[item.session_id] || 0) + 1;
                }
                continue;
            }
            const idx = s.comments.findIndex((c) => c.id === item.id);
            if (idx >= 0) {
                s.comments[idx] = item;
            } else {
                s.comments.unshift(item);
                this._flash(`c${item.id}`);
            }
        }
    }

    async onConversationNotification(payload) {
        const s = this.state;
        if (!s.session || (!this.isAll && !this._watchesAccount(payload.account_id))) {
            return;
        }
        for (const item of payload.items) {
            if (!item.last_message_at) {
                continue; // no message yet: not part of the list (load() excludes it too)
            }
            const idx = s.conversations.findIndex((c) => c.channel_id === item.channel_id);
            const isNewMessage = idx < 0 || s.conversations[idx].last_message_at !== item.last_message_at;
            if (idx >= 0) {
                s.conversations.splice(idx, 1);
            }
            s.conversations.unshift(item);
            s.conversations.sort((a, b) => (b.last_message_at || "").localeCompare(a.last_message_at || ""));
            for (const c of s.comments) {
                if (c.customer_id === item.customer_id) {
                    c.customer_unread = item.unread;
                }
            }
            if (item.channel_id === this.activeChannelId) {
                Object.assign(s.panel.channel, {
                    window_state: item.window_state,
                    window_expires_at: item.window_expires_at,
                });
                if (item.unread) {
                    this.orm.call("livestream.console", "mark_seen", [item.channel_id]); // already on screen
                }
            } else if (isNewMessage && item.unread) {
                this._flash(`v${item.channel_id}`);
            }
        }
    }

    async onBankNotification(payload) {
        const s = this.state;
        if (!s.session || !this._watchesAccount(payload.account_id)) {
            return;
        }
        let refresh = false;
        for (const item of payload.items) {
            const idx = s.bankTransactions.findIndex((t) => t.id === item.id);
            if (idx >= 0) {
                s.bankTransactions[idx] = item;
            } else {
                s.bankTransactions.unshift(item);
                this._flash(`t${item.id}`);
            }
            if (s.panel?.order && item.sale_order_id === s.panel.order.id) {
                refresh = true;
            }
        }
        if (refresh) {
            await this.refreshOrder();
        }
    }

    _flash(key) {
        this.state.highlight[key] = true;
        setTimeout(() => delete this.state.highlight[key], 2500);
    }

    // ------------------------------------------------------------------
    // Actions
    // ------------------------------------------------------------------
    async _run(fn) {
        this.state.busy = true;
        try {
            return await fn();
        } catch (e) {
            const message = e?.data?.message || e?.message || String(e);
            this.notification.add(message, { type: "danger" });
            return undefined;
        } finally {
            this.state.busy = false;
        }
    }

    async openComment(commentId) {
        await this._run(async () => {
            const res = await this.orm.call("livestream.comment", "action_open_conversation", [[commentId]]);
            this.state.activeCommentId = commentId;
            const idx = this.state.comments.findIndex((c) => c.id === commentId);
            if (idx >= 0) {
                this.state.comments[idx] = res.comment;
            }
            await this._loadPanel(commentId);
            await this._openThread(res.channel_id);
        });
    }

    async openConversation(customerId) {
        await this._run(async () => {
            const res = await this.orm.call("livestream.customer", "action_open_conversation", [[customerId]]);
            const idx = this.state.conversations.findIndex((c) => c.channel_id === res.channel_id);
            if (idx >= 0) {
                this.state.conversations[idx] = res.conversation;
            }
            this._applyPanel(await this.orm.call("livestream.console", "conversation_panel", [customerId]));
            await this._openThread(res.channel_id);
        });
    }

    async _openThread(channelId) {
        const channel = await this.store["discuss.channel"].getOrFetch(channelId);
        this.state.thread = channel?.thread || null;
        this.state.mobileTab = "chat";
    }

    async _loadPanel(commentId) {
        this._applyPanel(await this.orm.call("livestream.console", "order_panel", [commentId]));
    }

    _applyPanel(panel) {
        this.state.panel = panel;
        this.state.activeCommentId = panel.comment?.id || false;
        this.state.activeCustomerId = panel.customer_id;
        this.state.productResults = [];
        this._productQuery = "";
        const lines = panel.lines.length
            ? panel.lines.map((l) => ({ ...l }))
            : [];
        const total = lines.reduce((sum, l) => sum + l.quantity * l.price_unit, 0);
        this.state.form = {
            lines,
            phone: panel.customer.phone,
            name: panel.customer.name,
            street: panel.customer.street,
            deposit: this.state.defaultDeposit || Math.round((total * 0.3) / 1000) * 1000,
        };
    }

    async refreshPanel() {
        if (this.state.activeCommentId) {
            await this._loadPanel(this.state.activeCommentId);
        } else if (this.state.activeCustomerId) {
            this._applyPanel(
                await this.orm.call("livestream.console", "conversation_panel", [this.state.activeCustomerId])
            );
        }
    }

    async refreshOrder() {
        const order = this.state.panel?.order;
        if (!order) {
            return;
        }
        this.state.panel.order = await this.orm.call("livestream.console", "order_summary", [order.id]);
    }

    addLineFromTag(code) {
        const tag = (this.state.panel?.tags || []).find((t) => t.code === code);
        if (tag) {
            this.addProduct(tag);
        }
    }

    addProduct(product) {
        const existing = this.state.form.lines.find((l) => l.product_id === product.product_id);
        if (existing) {
            existing.quantity += 1;
        } else {
            this.state.form.lines.push({
                product_id: product.product_id,
                product_name: product.product_name,
                quantity: 1,
                price_unit: product.price_unit,
            });
        }
        this.state.productResults = [];
        this._productQuery = "";
    }

    async searchProducts(query) {
        const q = (query || "").trim();
        this._productQuery = q;
        if (q.length < 2) {
            this.state.productResults = [];
            return;
        }
        const companyId = this.state.panel?.company_id || false;
        const results = await this.orm.call("livestream.console", "search_products", [q], {
            company_id: companyId,
        });
        if (this._productQuery === q) {
            this.state.productResults = results;
        }
    }

    removeLine(index) {
        this.state.form.lines.splice(index, 1);
    }

    get formTotal() {
        return this.state.form.lines.reduce((s, l) => s + (Number(l.quantity) || 0) * (Number(l.price_unit) || 0), 0);
    }

    async createOrder() {
        const { form, activeCommentId, activeCustomerId } = this.state;
        if (!form.phone.trim()) {
            this.notification.add(_t("Enter the customer's phone number."), { type: "warning" });
            return;
        }
        await this._run(async () => {
            const [model, id] = activeCommentId
                ? ["livestream.comment", activeCommentId]
                : ["livestream.customer", activeCustomerId];
            await this.orm.call(model, "action_create_order", [
                [id],
                form.lines.map((l) => ({
                    product_id: l.product_id,
                    quantity: Number(l.quantity) || 1,
                    price_unit: Number(l.price_unit) || 0,
                })),
                form.phone,
                form.name,
                form.street,
                Number(form.deposit) || 0,
            ]);
            await this.refreshPanel();
            const conv = this.state.conversations.find((c) => c.channel_id === this.activeChannelId);
            if (conv) {
                conv.has_order = true;
            }
            this.notification.add(_t("Order %s created.", this.state.panel.order.name), { type: "success" });
        });
    }

    async sendDepositRequest() {
        const order = this.state.panel?.order;
        if (!order) {
            return;
        }
        await this._run(async () => {
            await this.orm.call("sale.order", "action_livestream_send_deposit_request", [[order.id]]);
            await this.refreshPanel();
        });
    }

    async copyTransferContent() {
        const order = this.state.panel?.order;
        if (order) {
            await navigator.clipboard.writeText(order.payment_ref);
            this.notification.add(_t("Copied %s", order.payment_ref), { type: "info" });
        }
    }

    async matchTransaction(txId, orderId) {
        await this._run(async () => {
            const res = await this.orm.call("livestream.bank.transaction", "action_match_manual", [[txId], orderId]);
            const idx = this.state.bankTransactions.findIndex((t) => t.id === txId);
            if (idx >= 0) {
                this.state.bankTransactions[idx] = res;
            }
            await this.refreshOrder();
            this.notification.add(_t("Deposit matched to %s.", res.sale_order_name), { type: "success" });
        });
    }

    // ------------------------------------------------------------------
    // Simulator
    // ------------------------------------------------------------------
    async simulateComment() {
        const open = this.state.sessions.filter((s) => s.state === "live");
        const target = this.isAll
            ? (open.find((s) => s.platform === "simulator") || open[0])?.id
            : this.state.session.id;
        if (!target) {
            this.notification.add(_t("No open source to simulate on."), { type: "warning" });
            return;
        }
        await this._run(() => this.orm.call("livestream.simulator", "simulate_comment", [target]));
    }

    async simulateCustomerReply(text) {
        const channelId = this.state.panel?.channel?.id;
        if (!channelId) {
            return;
        }
        await this._run(async () => {
            await this.orm.call("livestream.simulator", "simulate_customer_reply", [channelId, text]);
            await this.refreshPanel();
        });
    }

    _accountOfPanel() {
        return this.state.panel.comment.account_id || this.state.session.account_ids[0];
    }

    async simulateBank(amount, content) {
        if (!this.state.panel?.comment && !this.state.session.account_ids?.length) {
            this.notification.add(_t("No open source to simulate on."), { type: "warning" });
            return;
        }
        await this._run(() =>
            this.orm.call("livestream.simulator", "simulate_bank", [
                this.state.panel?.comment ? this._accountOfPanel() : this.state.session.account_ids[0],
                amount,
                content,
            ])
        );
    }
}
