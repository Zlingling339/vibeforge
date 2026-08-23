import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';
import { Item, Category } from '@/types';
import { calculateStatus } from '@/lib/utils';

export type ModalState = 'ADD_ITEM' | 'VIEW_ITEM' | null;

interface AppState {
  items: Item[];
  activeCategory: '全部' | Category;
  activeModal: ModalState;
  selectedItemId: string | null;
  toastMessage: string | null;

  setCategory: (category: '全部' | Category) => void;
  openModal: (modal: ModalState, itemId?: string) => void;
  closeModal: () => void;
  addItem: (itemData: Omit<Item, 'id' | 'status' | 'daysRemaining'>) => void;
  deleteItem: (id: string) => void;
  showToast: (message: string) => void;
  dismissToast: () => void;
}

export const useStore = create<AppState>()(
  persist(
    (set, get) => ({
      items: [],
      activeCategory: '全部',
      activeModal: null,
      selectedItemId: null,
      toastMessage: null,

      setCategory: (category) => set({ activeCategory: category }),

      openModal: (modal, itemId) => set({ activeModal: modal, selectedItemId: itemId || null }),

      closeModal: () => set({ activeModal: null, selectedItemId: null }),

      addItem: (itemData) => {
        const { status, daysRemaining } = calculateStatus(itemData.expirationDate);
        const newItem: Item = {
          ...itemData,
          id: crypto.randomUUID(),
          status,
          daysRemaining,
        };
        set((state) => ({ items: [...state.items, newItem] }));
        get().showToast('添加成功');
      },

      deleteItem: (id) => {
        set((state) => ({ items: state.items.filter((item) => item.id !== id) }));
        get().showToast('物品已移除');
      },

      showToast: (message) => {
        set({ toastMessage: message });
        setTimeout(() => {
          get().dismissToast();
        }, 3000);
      },

      dismissToast: () => set({ toastMessage: null }),
    }),
    {
      name: 'shelflife-storage',
      storage: createJSONStorage(() => localStorage),
      onRehydrateStorage: () => (state) => {
        if (state) {
          const updatedItems = state.items.map(item => {
            const { status, daysRemaining } = calculateStatus(item.expirationDate);
            return { ...item, status, daysRemaining };
          });
          state.items = updatedItems;
        }
      }
    }
  )
);
