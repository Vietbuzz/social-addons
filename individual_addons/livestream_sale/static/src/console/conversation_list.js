import { Component, types, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
import { platformInfo } from "./console_model";

export class ConversationList extends Component {
    static template = "livestream_sale.ConversationList";

    platformInfo = platformInfo;

    props = useProps({ model: types.object() });

    get model() {
        return this.props.model;
    }

    get state() {
        return this.props.model.state;
    }

    get filters() {
        return [
            ["all", _t("All")],
            ["unread", _t("Unread")],
            ["no_order", _t("No order")],
            ["expiring", _t("24h ending")],
        ];
    }

    time(value) {
        if (!value) {
            return "";
        }
        const dt = deserializeDateTime(value);
        const sameDay = dt.hasSame(luxon.DateTime.now(), "day");
        return formatDateTime(dt, { format: sameDay ? "HH:mm" : "dd/MM HH:mm" });
    }

    windowBadge(c) {
        return {
            open: ["text-bg-success", _t("24h open")],
            waiting: ["text-bg-warning", _t("Waiting")],
            closed: ["text-bg-secondary", _t("24h closed")],
        }[c.window_state] || ["text-bg-secondary", ""];
    }

    onSearch(ev) {
        this.state.search = ev.target.value;
    }
}
