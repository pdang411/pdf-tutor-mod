import { json } from "./api.js";

export class Flashcards {
  constructor() {
    this.deckId = null;
    this.cards = [];
    this.index = 0;
    this.revealed = false;
  }

  async clearSelection() {
    this.deckId = null;
    this.cards = [];
    this.index = 0;
    this.revealed = false;
    const deleteButton = document.querySelector("#delete-deck");
    if (deleteButton) deleteButton.hidden = true;
    const selector = document.querySelector("#review-deck");
    if (selector) selector.value = "";
    this.renderGrid();
  }

  async ensureValidDeck() {
    if (!this.deckId) return false;
    const decks = await json("/api/decks");
    if (decks.some((deck) => deck.id === this.deckId)) return true;
    // An open tab can keep a deck ID from a previous install.
    await this.clearSelection();
    return false;
  }

  async refreshDecks() {
    const decks = await json("/api/decks");
    const list = document.querySelector("#deck-list");
    const selector = document.querySelector("#review-deck");
    list.replaceChildren();
    selector.replaceChildren();
    if (this.deckId && !decks.some((deck) => deck.id === this.deckId)) {
      // The selected deck was deleted, or this tab is from an older install.
      await this.clearSelection();
    }
    if (!decks.length) {
      await this.clearSelection();
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "No saved decks yet.";
      list.append(empty);
      selector.add(new Option("No decks", ""));
      return;
    }
    for (const deck of decks) {
      const button = document.createElement("button");
      button.className = `deck-item${deck.id === this.deckId ? " selected" : ""}`;
      const title = document.createElement("strong");
      title.textContent = deck.title;
      const count = document.createElement("small");
      count.textContent = `${deck.card_count} cards`;
      button.append(title, count);
      button.addEventListener("click", () => this.open(deck.id));
      list.append(button);
      selector.add(new Option(deck.title, deck.id));
    }
    if (this.deckId) selector.value = this.deckId;
  }

  async open(deckId) {
    try {
      const result = await json(`/api/decks/${deckId}`);
      this.deckId = deckId;
      document.querySelector("#delete-deck").hidden = false;
      this.cards = result.cards;
      this.index = 0;
      this.revealed = false;
      this.renderGrid();
      this.renderReview();
      await this.refreshDecks();
    } catch (error) {
      if (/deck not found/i.test(error.message)) {
        await this.clearSelection();
        await this.refreshDecks();
        throw new Error("That deck was deleted. Generate a new deck or choose another deck.");
      }
      throw error;
    }
  }

  renderGrid() {
    const grid = document.querySelector("#card-grid");
    grid.replaceChildren();
    for (const card of this.cards) {
      const row = document.createElement("article");
      row.className = "card-row";
      const front = document.createElement("p");
      front.textContent = `Q · ${card.front}`;
      const back = document.createElement("p");
      back.className = "answer";
      back.textContent = `A · ${card.back}`;
      const actions = document.createElement("div");
      actions.className = "card-actions";
      const edit = document.createElement("button");
      edit.className = "button";
      edit.textContent = "Edit";
      edit.addEventListener("click", () => this.edit(card));
      const remove = document.createElement("button");
      remove.className = "button";
      remove.textContent = "Delete";
      remove.addEventListener("click", () => this.remove(card));
      actions.append(edit, remove);
      row.append(front, back, actions);
      grid.append(row);
    }
    this.renderReview();
  }

  async edit(card) {
    const front = window.prompt("Edit question", card.front);
    if (front === null || !front.trim()) return;
    const back = window.prompt("Edit answer", card.back);
    if (back === null || !back.trim()) return;
    await json(`/api/cards/${card.id}`, {
      method: "PATCH", body: JSON.stringify({ front: front.trim(), back: back.trim() }),
    });
    await this.open(this.deckId);
  }

  async remove(card) {
    if (!window.confirm("Delete this card? Its review history will also be removed.")) return;
    await json(`/api/cards/${card.id}`, { method: "DELETE" });
    await this.open(this.deckId);
  }

  renderReview() {
    const card = this.cards[this.index];
    document.querySelector("#review-front").textContent = card?.front || "No cards yet";
    document.querySelector("#review-back").textContent = card?.back || "";
    document.querySelector("#review-back").hidden = !card || !this.revealed;
    document.querySelector("#review-progress").textContent = card
      ? `Card ${this.index + 1} of ${this.cards.length}`
      : "Choose a deck to start.";
  }

  reveal() {
    if (!this.cards.length) return;
    this.revealed = !this.revealed;
    this.renderReview();
  }

  move(offset) {
    if (!this.cards.length) return;
    this.index = (this.index + offset + this.cards.length) % this.cards.length;
    this.revealed = false;
    this.renderReview();
  }

  shuffle() {
    for (let index = this.cards.length - 1; index > 0; index--) {
      const other = Math.floor(Math.random() * (index + 1));
      [this.cards[index], this.cards[other]] = [this.cards[other], this.cards[index]];
    }
    this.index = 0;
    this.revealed = false;
    this.renderReview();
  }

  async rate(rating, responseText = "") {
    const card = this.cards[this.index];
    if (!card) return;
    await json(`/api/cards/${card.id}/review`, {
      method: "POST", body: JSON.stringify({ rating, response_text: responseText }),
    });
    this.move(1);
  }
}
