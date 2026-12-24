"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.Price = void 0;
exports.label = label;
var Kind;
(function (Kind) {
    Kind[Kind["Old"] = 0] = "Old";
    Kind[Kind["New"] = 1] = "New";
})(Kind || (Kind = {}));
class Price {
    items;
    constructor(items) {
        this.items = items;
    }
    total() {
        return this.items
            .map((item) => item.price)
            .reduce((sum, price) => sum + price, 0);
    }
    never() {
        return Kind[Kind.Old];
    }
}
exports.Price = Price;
function label(price) {
    if (price > 100) {
        return 'дорого';
    }
    return 'дёшево';
}
//# sourceMappingURL=price.js.map