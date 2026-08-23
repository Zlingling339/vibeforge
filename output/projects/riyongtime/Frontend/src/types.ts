export const CATEGORIES = ['食品', '护肤美妆', '药品', '日用杂货'] as const;
export type Category = typeof CATEGORIES[number];

export type ItemStatus = '正常' | '临期' | '已过期';

export interface Item {
  id: string;
  name: string;
  category: Category;
  productionDate?: string; // YYYY-MM-DD
  expirationDate: string; // YYYY-MM-DD
  status: ItemStatus;
  daysRemaining: number;
}
