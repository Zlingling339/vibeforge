import { type ClassValue, clsx } from "clsx"
import { twMerge } from "tailwind-merge"
import { ItemStatus } from "@/types";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function getTodayDateString() {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return today.toISOString().split('T')[0];
}

export function calculateStatus(expirationDate: string): { status: ItemStatus; daysRemaining: number } {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const expDate = new Date(expirationDate);
  expDate.setHours(0, 0, 0, 0);

  const diffTime = expDate.getTime() - today.getTime();
  const daysRemaining = Math.ceil(diffTime / (1000 * 60 * 60 * 24));

  let status: ItemStatus;
  if (daysRemaining < 0) {
    status = '已过期';
  } else if (daysRemaining <= 30) {
    status = '临期';
  } else {
    status = '正常';
  }

  return { status, daysRemaining };
}
